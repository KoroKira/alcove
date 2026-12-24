import json
import asyncio
import logging
import os
import uuid
from uuid import UUID
from typing import Optional, Any, Dict, List, Tuple
from datetime import datetime, timezone

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from redis import asyncio as aioredis
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from dependencies import UserSession, get_session_domain, PadAccess
from cache import RedisClient
from domain.pad import Pad
from database.database import async_session
from workers.canvas_worker import CanvasWorker
from config import ALLOWED_ORIGINS, PAD_DEV_MODE, ALCOVE_DEMO_MODE
from application.authorization import authorize_read, authorize_write
from application.api_tokens import ApiTokenService
from application.principal import Principal, principal_from_session
from application.revocation import (
    REVOCATION_CHANNEL,
    event_affects,
)
from database.models import PadStore

logger = logging.getLogger(__name__)

ws_router = APIRouter()

STREAM_EXPIRY = 3600
PAD_USERS_EXPIRY = 3600  # Expiry time for the pad users hash
POINTER_CHANNEL_PREFIX = "pad:pointer:updates:"  # Prefix for pointer update pub/sub channels
MUTATING_MESSAGE_TYPES = frozenset({"scene_update", "appstate_update"})

# ── Lot D bounds ─────────────────────────────────────────────────────
# A WebSocket used to pin a pooled DB connection for its whole life
# (the handler session and the access-check session were opened at
# connect and never committed/rolled back), the canvas worker task
# for a pad ran forever after the first join, and nothing capped how
# many sockets one user could hold or how large one frame could be.
# Now: DB sessions are short (one per check/mutation, closed right
# after), the canvas worker stops when the last client of a pad
# leaves, sockets per user and connection rate are capped, and one
# frame is at most 2 MiB (also enforced by uvicorn --ws-max-size in
# scripts/startup.sh; the check here covers other servers/tests).
WS_MAX_MESSAGE_BYTES = int(
    os.getenv("ALCOVE_WS_MAX_MESSAGE_BYTES", str(2 * 1024 * 1024))
)
WS_MAX_PER_USER = int(os.getenv("ALCOVE_WS_MAX_PER_USER", "20"))
WS_CONNECT_PER_MINUTE = float(
    os.getenv("ALCOVE_WS_CONNECT_PER_MINUTE", "30")
)

from services.rate_limit import TokenBucket as _TokenBucket

# Per-user connection-rate bucket (the IP bucket in
# services.rate_limit still applies at the middleware layer; this
# one stops a single account reconnect-storming from many IPs).
_ws_connect_bucket = _TokenBucket(
    burst=max(5, WS_CONNECT_PER_MINUTE / 3),
    per_minute=WS_CONNECT_PER_MINUTE,
)
# Live sockets per user (pad + notifications), this process.
_ws_per_user: Dict[str, int] = {}
# Live clients per pad in this process: pad_id -> {count, pad_type,
# lock}. The lock serialises join/leave so the canvas worker start
# (first client) and stop (last client) cannot race a reconnect.
_pad_clients: Dict[UUID, Dict[str, Any]] = {}


def _ws_connect_allowed(user_id: Any) -> bool:
    ok, _retry = _ws_connect_bucket.allow(str(user_id))
    _ws_connect_bucket.prune()
    return ok


def _try_register_ws(user_id: Any) -> bool:
    key = str(user_id)
    if _ws_per_user.get(key, 0) >= WS_MAX_PER_USER:
        return False
    _ws_per_user[key] = _ws_per_user.get(key, 0) + 1
    return True


def _unregister_ws(user_id: Any) -> None:
    key = str(user_id)
    remaining = _ws_per_user.get(key, 0) - 1
    if remaining <= 0:
        _ws_per_user.pop(key, None)
    else:
        _ws_per_user[key] = remaining


async def _join_pad(pad_id: UUID, pad_type: str) -> None:
    """Register a client; first canvas client starts the worker."""
    entry = _pad_clients.setdefault(
        pad_id, {"count": 0, "pad_type": pad_type, "lock": asyncio.Lock()}
    )
    async with entry["lock"]:
        entry["count"] += 1
        entry["pad_type"] = pad_type
        if entry["count"] == 1 and pad_type == "canvas":
            # Ensure the canvas worker is processing this pad's stream.
            # Critical after server restarts: stale worker_id in Redis
            # cache tricks ensure_worker() into returning True, so we
            # must start directly.
            try:
                canvas_worker = await CanvasWorker.get_instance()
                await canvas_worker.start_processing_pad(pad_id)
            except Exception:
                entry["count"] -= 1
                if entry["count"] <= 0:
                    _pad_clients.pop(pad_id, None)
                raise


async def _leave_pad(pad_id: UUID) -> bool:
    """Unregister a client; last canvas client stops the worker.

    Returns True when this was the last client. Stopping is graceful
    (drain stream, flush, final DB save, drop in-memory state), so a
    pad nobody has open costs no task, no periodic save and no RAM.
    A reconnect during the stop waits on the per-pad lock, then
    starts the worker again, bounded by the worker's drain.
    """
    entry = _pad_clients.get(pad_id)
    if entry is None:
        return True
    async with entry["lock"]:
        entry["count"] -= 1
        if entry["count"] > 0:
            return False
        _pad_clients.pop(pad_id, None)
        if entry["pad_type"] == "canvas":
            worker = await CanvasWorker.get_instance()
            await worker.stop_processing_pad(pad_id, graceful=True)
        return True


class WebSocketMessage(BaseModel):
    type: str
    pad_id: Optional[str] = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    user_id: Optional[str] = None        # ID of the user related to the event or sending the message
    connection_id: Optional[str] = None  # Connection ID related to the event or sending the message
    data: Optional[Any] = None           # Payload; structure depends entirely on 'type'

    @field_validator('timestamp', mode='before')
    @classmethod
    def ensure_datetime_object(cls, v):
        if isinstance(v, str):
            if v.endswith('Z'):
                return datetime.fromisoformat(v[:-1] + '+00:00')
            return datetime.fromisoformat(v)
        if isinstance(v, datetime):
            return v
        raise ValueError("Timestamp must be a datetime object or an ISO 8601 string")

    class Config:
        json_encoders = {
            datetime: lambda dt: dt.isoformat().replace('+00:00', 'Z') if dt.tzinfo else dt.replace(tzinfo=timezone.utc).isoformat().replace('+00:00', 'Z')
        }

async def get_ws_user(
    websocket: WebSocket,
) -> Optional[Principal]:
    """WebSocket-specific authentication dependency.

    Lot D: no ``Depends(get_session)`` here — a yielded dependency
    session stays open for the whole socket life and pins a pooled
    DB connection. Bearer-token auth opens a short session, uses it,
    and closes it before the socket is accepted.
    """
    try:
        authorization = websocket.headers.get("authorization", "")
        if authorization:
            scheme, _, credentials = authorization.partition(" ")
            if scheme.lower() != "bearer" or not credentials.strip():
                return None
            async with async_session() as session:
                principal = await ApiTokenService(session).authenticate(credentials.strip())
            if principal is None or not principal.has_scope("pads:read"):
                return None
            return principal

        session_id = websocket.cookies.get('session_id')
        if not session_id:
            return None

        current_session_domain = await get_session_domain()

        session_data = await current_session_domain.get(session_id)
        if not session_data:
            return None

        if current_session_domain.is_token_expired(session_data):
            success, new_session_data = await current_session_domain.refresh_token(session_id, session_data)
            if not success:
                return None
            session_data = new_session_data

        user = await UserSession.create(
            access_token=session_data.get('access_token'),
            token_data=session_data,
            session_domain=current_session_domain
        )
        return principal_from_session(user)
    except Exception as e:
        logger.exception("Error in WebSocket authentication")
        return None


async def publish_event_to_redis(redis_client: aioredis.Redis, stream_key: str, event_model: WebSocketMessage):
    """Formats event data from WebSocketMessage model and publishes it to a Redis stream."""
    message_dict = event_model.model_dump() 

    # Ensure all values are suitable for Redis stream (mostly strings, or numbers)
    field_value_dict = {}
    for k, v in message_dict.items():
        if isinstance(v, datetime):
            field_value_dict[k] = v.isoformat().replace('+00:00', 'Z')
        elif isinstance(v, (dict, list)): # Serialize complex data field to JSON string
            field_value_dict[k] = json.dumps(v)
        elif v is None:
            continue # Optionally skip None values or convert to empty string
        else:
            field_value_dict[k] = str(v)
            
    try:
        async with redis_client.pipeline() as pipe:
            # Add message to stream
            await pipe.xadd(stream_key, field_value_dict, maxlen=100, approximate=True)
            # Set expiration on the stream key
            await pipe.expire(stream_key, STREAM_EXPIRY)
            await pipe.execute()
    except Exception:
        logger.exception("Error publishing event to Redis stream %s", stream_key)

async def publish_pointer_update(redis_client: aioredis.Redis, pad_id: UUID, message: WebSocketMessage):
    """
    Publish pointer updates through Redis pub/sub instead of streams.
    Since we don't care about persistence or consuming history for pointer updates,
    pub/sub is more efficient than streams for this high-frequency data.
    """
    try:
        channel = f"{POINTER_CHANNEL_PREFIX}{pad_id}"
        # Serialize the message and publish it
        message_json = message.model_dump_json()
        await redis_client.publish(channel, message_json)
    except Exception:
        logger.exception("Error publishing pointer update to Redis pub/sub for pad %s", pad_id)

async def check_pad_access(pad_id: UUID, user: Principal, session: AsyncSession) -> Tuple[bool, Optional[str]]:
    """Check if user still has access to the pad. Returns (has_access, error_reason).

    Authorization projection only, like the per-mutation re-read in
    ``_handle_received_data``: this runs every 30 s per open socket
    (plus on every revocation event) and its result is a boolean, so
    it must never load the pad content. The previous PadAccess path
    selected every column including ``data``, then re-read and
    JSON-decoded the whole cached pad from Redis, per check.
    Decisions and reasons are unchanged: missing or trashed pad is
    "Pad not found", a refused read is PadAccess's READ denial.
    The initial join still goes through PadAccess, which needs the
    pad itself (scene init, canvas worker).
    """
    try:
        pad = await session.get(
            PadStore, pad_id,
            options=[load_only(
                PadStore.id, PadStore.owner_id, PadStore.sharing_policy,
                PadStore.whitelist, PadStore.folder, PadStore.deleted_at,
                raiseload=True,
            )],
        )
        if pad is None or pad.deleted_at is not None:
            return False, "Pad not found"
        if not await authorize_read(session, user, pad):
            return False, "Not authorized to access this pad"
        return True, None
    except Exception as e:
        return False, str(e)

async def _recheck_access_and_close(
    websocket: WebSocket,
    pad_id: UUID,
    user: Principal,
    redis_client: aioredis.Redis,
    stream_key: str,
    connection_id: str,
    session_factory=None,
) -> bool:
    """Re-read access from the database; close the socket if gone.

    Returns True when the socket was closed. Shared by the periodic
    check and the revocation bus so both enforce the same boundary.
    Lot D: the check opens its own short session and closes it;
    nothing DB-related is held between checks.
    """
    factory = session_factory or async_session
    async with factory() as session:
        if getattr(user, "is_api_token", False) and not await ApiTokenService(session).is_active(user):
            await websocket.close(code=4001, reason="API token expired or revoked")
            return True
        has_access, error_reason = await check_pad_access(pad_id, user, session)

    if has_access:
        return False
    disconnect_message = WebSocketMessage(
        type="force_disconnect",
        pad_id=str(pad_id),
        user_id=str(user.id),
        connection_id=connection_id,
        data={"reason": error_reason}
    )
    # Publish the disconnect message so other clients know
    await publish_event_to_redis(redis_client, stream_key, disconnect_message)
    await websocket.close(code=4003, reason=error_reason)
    return True


async def periodic_auth_check(
    websocket: WebSocket,
    pad_id: UUID,
    user: Principal,
    redis_client: aioredis.Redis,
    stream_key: str,
    connection_id: str,
    session_factory=None,
):
    """Periodically check if the user still has access to the pad.

    Safety net only: revocation itself travels on the Redis bus
    (``watch_revocation_events``) and closes the socket in well
    under five seconds. This 30 s re-check covers a lost publish
    and silent expiries (grant/token expiry has no gesture).
    """
    while websocket.client_state.CONNECTED:
        try:
            if await _recheck_access_and_close(
                    websocket, pad_id, user, redis_client, stream_key,
                    connection_id, session_factory):
                break
        except Exception:
            logger.exception("Error in periodic auth check for %s", connection_id[:5])
            break
        await asyncio.sleep(30)


async def watch_revocation_events(
    websocket: WebSocket,
    pad_id: UUID,
    user: Principal,
    redis_client: aioredis.Redis,
    stream_key: str,
    connection_id: str,
    session_factory=None,
):
    """Close this socket as soon as a revocation gesture lands.

    Subscribes to the revocation bus (application.revocation); an
    event naming this user or this API token triggers the same
    database re-check as the periodic task, immediately. Events for
    other users, and events after which this pad is still readable
    (the member's own pads), leave the socket open.
    """
    pubsub = redis_client.pubsub()
    try:
        await pubsub.subscribe(REVOCATION_CHANNEL)
        while websocket.client_state.CONNECTED:
            message = await pubsub.get_message(
                ignore_subscribe_messages=True, timeout=1.0)
            if not message or message.get("type") != "message":
                continue
            try:
                event = json.loads(message["data"])
            except (TypeError, ValueError):
                continue
            if not isinstance(event, dict) or not event_affects(
                    event, user_id=user.id, token_id=getattr(user, "token_id", None)):
                continue
            if await _recheck_access_and_close(
                    websocket, pad_id, user, redis_client, stream_key,
                    connection_id, session_factory):
                return
    except asyncio.CancelledError:
        raise
    except Exception:
        if websocket.client_state.CONNECTED:
            logger.exception(
                "Revocation watcher failed for %s", connection_id[:5])
    finally:
        try:
            await pubsub.unsubscribe(REVOCATION_CHANNEL)
            await pubsub.close()
        except Exception:
            logger.debug("Revocation pubsub cleanup failed", exc_info=True)


async def _handle_received_data(raw_data: str, pad_id: UUID, user: Principal,
                               redis_client: aioredis.Redis, stream_key: str, connection_id: str,
                               session_factory=None) -> bool:
    """Processes decoded message data, wraps it in WebSocketMessage, and publishes to Redis.

    Lot D: frames over ``WS_MAX_MESSAGE_BYTES`` (2 MiB) are refused,
    and the per-mutation authorization re-read uses a short session
    opened for that message only — no DB session (hence no pooled
    connection) is held for the socket's life. Pointer updates touch
    no DB at all.
    """
    try:
        if len(raw_data.encode("utf-8")) > WS_MAX_MESSAGE_BYTES:
            logger.warning(
                "Rejected oversized WebSocket message (%d bytes, conn %s)",
                len(raw_data), connection_id[:5],
            )
            return False

        client_message_dict = json.loads(raw_data)

        message_type = client_message_dict.get("type")
        if message_type in MUTATING_MESSAGE_TYPES and ALCOVE_DEMO_MODE:
            logger.warning("Rejected WebSocket mutation in read-only demo mode")
            return False
        if message_type in MUTATING_MESSAGE_TYPES:
            has_write_scope = getattr(user, "has_scope", lambda _: True)("pads:write")
            if not has_write_scope:
                logger.warning("Rejected WebSocket mutation without pads:write for %s", user.id)
                return False
            # Re-read the pad before each mutation so a whitelist revocation
            # takes effect without waiting for a reconnect. Public pads are
            # deliberately read-only until explicit editor roles exist.
            factory = session_factory or async_session
            async with factory() as session:
                # A revoked agent loses write access on the very next
                # frame, not at the periodic check: the pad role alone
                # would still authorize a dead token's owner identity.
                if getattr(user, "is_api_token", False) and not await ApiTokenService(
                        session).is_active(user):
                    logger.warning(
                        "Rejected WebSocket mutation from revoked token %s",
                        user.token_id)
                    return False
                # authorize_write only needs ownership, sharing and folder
                # grants. Avoid decoding the stored scene on every frame.
                current_pad = await session.get(
                    PadStore, pad_id,
                    options=[load_only(
                        PadStore.id, PadStore.owner_id, PadStore.sharing_policy,
                        PadStore.whitelist, PadStore.folder, raiseload=True,
                    )],
                )
                authorized = bool(
                    current_pad
                    and await authorize_write(session, user, current_pad)
                )
            if not authorized:
                logger.warning("Rejected read-only WebSocket mutation for pad %s by user %s", pad_id, user.id)
                return False
        elif message_type != "pointer_update":
            logger.warning("Rejected unsupported client WebSocket message type %r", message_type)
            return False

        # Create a WebSocketMessage instance from the client's data
        processed_message = WebSocketMessage(
            type=client_message_dict.get("type", "unknown_client_message"),
            pad_id=str(pad_id),
            user_id=str(user.id),
            connection_id=connection_id,
            timestamp=datetime.now(timezone.utc),
            data=client_message_dict.get("data")
        )

        if processed_message.type == 'pointer_update':
            await publish_pointer_update(redis_client, pad_id, processed_message)
        else:
            await publish_event_to_redis(redis_client, stream_key, processed_message)

        return True

    except WebSocketDisconnect:
        raise
    except json.JSONDecodeError:
        logger.warning("Invalid JSON received (conn %s)", connection_id[:5])
        return False
    except Exception:
        logger.exception("Error processing message from conn %s", connection_id[:5])
        return False


async def consume_redis_stream(redis_client: aioredis.Redis, stream_key: str, 
                              websocket: WebSocket, connection_id: str, last_id: str = '$'):
    """Consumes messages from Redis stream, parses to WebSocketMessage, and forwards them."""
    while websocket.client_state.CONNECTED:
        try:
            # Read from Redis stream
            streams = await redis_client.xread({stream_key: last_id}, count=5, block=1000)
            
            if not streams:
                await asyncio.sleep(0)
                continue
                
            stream_name, stream_messages = streams[0]
            for message_id, message_data_raw_redis in stream_messages:
                if not websocket.client_state.CONNECTED:
                    return
                    
                # Convert raw Redis data to a standard dict
                redis_dict = {}
                for k, v in message_data_raw_redis.items():
                    key = k.decode() if isinstance(k, bytes) else k
                    value_str = v.decode() if isinstance(v, bytes) else v
                    
                    # Parse 'data' field if it's JSON
                    if key == 'data':
                        try:
                            redis_dict[key] = json.loads(value_str)
                        except json.JSONDecodeError:
                            redis_dict[key] = value_str
                    elif key == 'pad_id' and value_str == 'None':
                         redis_dict[key] = None
                    else:
                        redis_dict[key] = value_str
                
                try:
                    # Create WebSocketMessage and send to client (if not from this connection)
                    message_to_send = WebSocketMessage(**redis_dict)
                    
                    if message_to_send.connection_id != connection_id and websocket.client_state.CONNECTED and message_to_send.type != 'appstate_update':
                        await websocket.send_text(message_to_send.model_dump_json())
                except Exception as e:
                    logger.exception("Error sending message from Redis")
                
                last_id = message_id
                
        except Exception as e:
            if websocket.client_state.CONNECTED:
                logger.exception("Error in Redis stream consumer for %s", stream_key)
            return


async def consume_pointer_updates(redis_client: aioredis.Redis, pad_id: UUID, 
                                websocket: WebSocket, connection_id: str):
    """Consumes pointer updates from Redis pub/sub channel and forwards them to the client."""
    channel = f"{POINTER_CHANNEL_PREFIX}{pad_id}"
    pubsub = redis_client.pubsub()
    
    try:
        await pubsub.subscribe(channel)
        
        # Process messages as they arrive
        while websocket.client_state.CONNECTED:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            
            if message and message["type"] == "message":
                try:
                    # Parse the message data
                    message_data = json.loads(message["data"])
                    pointer_message = WebSocketMessage(**message_data)
                    
                    # Only forward messages from other connections
                    if pointer_message.connection_id != connection_id and websocket.client_state.CONNECTED:
                        await websocket.send_text(message["data"])
                except Exception as e:
                    logger.exception("Error processing pointer update")

            # Prevent CPU hogging
            await asyncio.sleep(0)
    
    except Exception as e:
        if websocket.client_state.CONNECTED:
            logger.exception("Error in pointer update consumer for %s", pad_id)
    finally:
        # Clean up the subscription
        try:
            await pubsub.unsubscribe(channel, REVOCATION_CHANNEL)
            await pubsub.close()
        except Exception:
            logger.debug("PubSub cleanup failed for %s", pad_id, exc_info=True)


async def add_connection(redis_client: aioredis.Redis, pad_id: UUID, user_id: str, 
                         username: str, connection_id: str) -> None:
    """Add a user connection to the pad users hash in Redis."""
    key = f"pad:users:{pad_id}"
    try:
        # Get existing user data if any
        user_data_str = await redis_client.hget(key, user_id)
        
        if user_data_str:
            user_data = json.loads(user_data_str)
            # Add the connection ID if it doesn't exist
            if connection_id not in user_data["connections"]:
                user_data["connections"].append(connection_id)
        else:
            # Create new user data
            user_data = {
                "username": username,
                "connections": [connection_id]
            }
        
        # Update the hash in Redis
        await redis_client.hset(key, user_id, json.dumps(user_data))
        # Set expiry on the hash
        await redis_client.expire(key, PAD_USERS_EXPIRY)
    except Exception as e:
        logger.exception("Error adding connection to Redis")

async def remove_connection(redis_client: aioredis.Redis, pad_id: UUID, user_id: str, 
                           connection_id: str) -> None:
    """Remove a user connection from the pad users hash in Redis."""
    key = f"pad:users:{pad_id}"
    try:
        # Get existing user data
        user_data_str = await redis_client.hget(key, user_id)
        
        if user_data_str:
            user_data = json.loads(user_data_str)
            
            # Remove the connection
            if connection_id in user_data["connections"]:
                user_data["connections"].remove(connection_id)
            
            # If there are still connections, update the user data
            if user_data["connections"]:
                await redis_client.hset(key, user_id, json.dumps(user_data))
            else:
                # If no connections left, remove the user from the hash
                await redis_client.hdel(key, user_id)
            
            # Refresh expiry on the hash if it still exists
            if await redis_client.exists(key):
                await redis_client.expire(key, PAD_USERS_EXPIRY)
    except Exception as e:
        logger.exception("Error removing connection from Redis")

@ws_router.websocket("/ws/pad/{pad_id}")
async def websocket_endpoint(
    websocket: WebSocket,
    pad_id: UUID,
    user: Optional[Principal] = Depends(get_ws_user)
):
    """WebSocket endpoint for pad collaboration.

    Lot D bounds: per-user connection rate + live-socket cap (1013
    when exceeded), 2 MiB max frame (1009), short DB sessions only
    (initial access check, then one per mutation / periodic check),
    and the canvas worker stops when the last client leaves.
    """
    origin = websocket.headers.get("origin")
    # Browsers always send Origin on a WebSocket handshake. Production also
    # refuses a missing Origin; dev mode accepts non-browser clients without one
    # but never a web page from an origin that is not on the allowlist.
    if origin is None:
        origin_ok = PAD_DEV_MODE
    else:
        origin_ok = origin in ALLOWED_ORIGINS
    if not origin_ok:
        await websocket.close(code=4003, reason="Origin not allowed")
        return
    if not user:
        await websocket.close(code=4001, reason="Authentication required")
        return
    if not _ws_connect_allowed(user.id):
        await websocket.close(code=1013, reason="Too many connections")
        return
    if not _try_register_ws(user.id):
        await websocket.close(code=1013, reason="Too many open connections")
        return

    connection_id = None  # Initialize connection_id before try block
    redis_client = None  # Initialize redis_client before try block
    stream_key = f"pad:stream:{pad_id}"
    joined = False
    pad_type = "canvas"

    try:
        # The canvas worker debounces cache writes (issue #55): flush
        # first so the pad loaded below — and the SCENE_INIT built
        # from it — includes diffs from the last debounce window. A
        # joining client must never receive a scene older than what
        # connected peers already applied. No-op without worker state.
        try:
            worker = await CanvasWorker.get_instance()
            await worker.flush_pad(pad_id)
        except Exception:
            logger.warning("Canvas flush before join failed for pad %s", pad_id, exc_info=True)

        # Short session for the initial access check only; it is
        # closed before the socket is accepted (lot D).
        async with async_session() as session:
            pad_access = PadAccess()
            try:
                pad, _ = await pad_access(pad_id, user, session)
            except HTTPException as e:
                await websocket.close(code=e.status_code, reason=e.detail)
                return
        pad_type = getattr(pad, "pad_type", "canvas") or "canvas"

        # Accept the connection and set up
        await websocket.accept()
        connection_id = str(uuid.uuid4())
        redis_client = await RedisClient.get_instance()

        # First canvas client starts the worker (see _join_pad).
        await _join_pad(pad_id, pad_type)
        joined = True

        await add_connection(redis_client, pad_id, str(user.id), user.username, connection_id)

        # Send connected message to client with connected users info
        connected_users = await pad.get_connected_users()
        connected_msg = WebSocketMessage(
            type="connected",
            pad_id=str(pad_id),
            user_id=str(user.id),
            connection_id=connection_id,
            data={
                "collaboratorsList": connected_users
            }
        )
        await websocket.send_text(connected_msg.model_dump_json())

        # Send saved scene data so the client can load the correct pad state.
        # This is the authoritative SCENE_INIT — client will replace (not reconcile) its canvas.
        if pad_type != 'document':
            pad_elements = (pad.data or {}).get("elements", [])
            if pad_elements:
                scene_init_msg = WebSocketMessage(
                    type="scene_update",
                    pad_id=str(pad_id),
                    user_id=str(user.id),
                    connection_id=connection_id,
                    data={
                        "update_subtype": "SCENE_INIT",
                        "elements": pad_elements,
                    }
                )
                await websocket.send_text(scene_init_msg.model_dump_json())

        # Broadcast user joined message
        join_event_data = {"username": user.username}
        join_message = WebSocketMessage(
            type="user_joined",
            pad_id=str(pad_id),
            user_id=str(user.id),
            connection_id=connection_id,
            data=join_event_data
        )
        await publish_event_to_redis(redis_client, stream_key, join_message)

        # Handle incoming messages from client
        async def handle_websocket_messages():
            while websocket.client_state.CONNECTED:
                try:
                    data = await websocket.receive_text()
                    if len(data.encode("utf-8")) > WS_MAX_MESSAGE_BYTES:
                        await websocket.close(
                            code=1009, reason="Message too large"
                        )
                        break
                    accepted = await _handle_received_data(data, pad_id, user, redis_client, stream_key, connection_id)
                    if not accepted and websocket.client_state.CONNECTED:
                        await websocket.send_text(WebSocketMessage(
                            type="error",
                            pad_id=str(pad_id),
                            data={"code": "read_only", "message": "This pad is read-only for the current user."}
                        ).model_dump_json())
                except WebSocketDisconnect as e:
                    logger.info("WS disconnected (user %s conn %s): %s", str(user.id)[:5], connection_id[:5], e.reason)
                    break
                except json.JSONDecodeError:
                    logger.warning("Invalid JSON received from conn %s", connection_id[:5])
                    await websocket.send_text(WebSocketMessage(
                        type="error",
                        pad_id=str(pad_id),
                        data={"message": "Invalid message format. Please send valid JSON."}
                    ).model_dump_json())
                except Exception as e:
                    logger.exception("Error in WebSocket connection for %s", connection_id[:5])
                    break

        # Set up tasks for message handling. Each task opens its own
        # short DB sessions as needed; none holds one while idle.
        ws_task = asyncio.create_task(handle_websocket_messages())
        redis_task = asyncio.create_task(
            consume_redis_stream(redis_client, stream_key, websocket, connection_id, last_id='$')
        )
        pointer_task = asyncio.create_task(
            consume_pointer_updates(redis_client, pad_id, websocket, connection_id)
        )
        auth_task = asyncio.create_task(
            periodic_auth_check(websocket, pad_id, user, redis_client, stream_key, connection_id)
        )
        revocation_task = asyncio.create_task(
            watch_revocation_events(
                websocket, pad_id, user, redis_client, stream_key, connection_id)
        )

        # Wait for any task to complete
        done, pending = await asyncio.wait(
            [ws_task, redis_task, pointer_task, auth_task, revocation_task],
            return_when=asyncio.FIRST_COMPLETED
        )

        # Cancel pending tasks
        for task in pending:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("WS task failed during shutdown for %s", pad_id)

    except Exception as e:
        logger.exception("Error in WebSocket connection")

    finally:
        # Cleanup must run to completion even if this task is being
        # cancelled (abrupt disconnect / server shutdown): the leave
        # message, Redis presence removal, canvas-worker stop on last
        # client and the per-user slot release are all in here, and a
        # bare await in a finally dies on the first CancelledError.
        # Each Redis step is time-bounded so a dead Redis cannot hang
        # the shielded cleanup forever.
        async def _cleanup() -> None:
            if connection_id:  # Only clean up if connection_id was set
                if redis_client:
                    # Send user left message (before a possible worker
                    # stop, so remaining clients see it promptly)
                    try:
                        leave_message = WebSocketMessage(
                            type="user_left",
                            pad_id=str(pad_id),
                            user_id=str(user.id),
                            connection_id=connection_id,
                            data={}
                        )
                        await asyncio.wait_for(
                            publish_event_to_redis(
                                redis_client, stream_key, leave_message
                            ),
                            timeout=5,
                        )
                    except Exception as e:
                        logger.exception("Error publishing leave message")

                    # Remove the connection from Redis
                    try:
                        await asyncio.wait_for(
                            remove_connection(
                                redis_client, pad_id, str(user.id),
                                connection_id,
                            ),
                            timeout=5,
                        )
                    except Exception as e:
                        logger.exception("Error removing connection from Redis")

                if joined:
                    # Last canvas client: graceful worker stop (drain +
                    # flush + final save + drop state). Otherwise flush
                    # this pad now so no diff is lost on disconnect.
                    try:
                        was_last = await _leave_pad(pad_id)
                        if not (was_last and pad_type == "canvas"):
                            worker = await CanvasWorker.get_instance()
                            await worker.save_pad(pad_id)
                    except Exception:
                        logger.exception(
                            "Error leaving pad %s on disconnect", pad_id
                        )

            _unregister_ws(user.id)

            # Close the WebSocket if still connected
            if websocket.client_state.CONNECTED:
                try:
                    await websocket.close()
                except Exception:
                    logger.debug(
                        "WebSocket close failed for %s", pad_id,
                        exc_info=True,
                    )

        cleanup_task = asyncio.ensure_future(_cleanup())
        cancelled = False
        while not cleanup_task.done():
            try:
                await asyncio.shield(cleanup_task)
            except asyncio.CancelledError:
                cancelled = True
        if cancelled:
            # Cleanup is bounded and the socket is ending either way;
            # finish normally instead of propagating the cancellation
            # into the server/test harness after the work is done.
            current = asyncio.current_task()
            if current is not None and hasattr(current, "uncancel"):
                current.uncancel()


@ws_router.websocket("/ws/notifications")
async def notifications_websocket(
    websocket: WebSocket,
    user: Optional[Principal] = Depends(get_ws_user),
):
    """Realtime notifications channel (issue #74).

    One Redis pub/sub channel per user; emitters publish after commit via
    ``application.notifications.publish``. The client treats every message
    as a hint to refetch and also polls, so a dropped push is not a lost
    notification. Lot D: same per-user rate/cap as pad sockets.
    """
    origin = websocket.headers.get("origin")
    origin_ok = PAD_DEV_MODE if origin is None else origin in ALLOWED_ORIGINS
    if not origin_ok:
        await websocket.close(code=4003, reason="Origin not allowed")
        return
    if not user:
        await websocket.close(code=4001, reason="Authentication required")
        return
    if not _ws_connect_allowed(user.id):
        await websocket.close(code=1013, reason="Too many connections")
        return
    if not _try_register_ws(user.id):
        await websocket.close(code=1013, reason="Too many open connections")
        return

    from application.notifications import channel_for

    try:
        await websocket.accept()
        redis_client = await RedisClient.get_instance()
        pubsub = redis_client.pubsub()
        channel = channel_for(user.id)

        async def forward() -> None:
            # Also listen to the revocation bus: a socket authenticated
            # by a revoked API token closes immediately instead of
            # streaming notifications to a dead credential. Browser
            # sessions are unaffected (member removal is per-workspace,
            # not a logout).
            await pubsub.subscribe(channel, REVOCATION_CHANNEL)
            await websocket.send_text(json.dumps({"type": "notifications_connected"}))
            while True:
                message = await pubsub.get_message(
                    ignore_subscribe_messages=True, timeout=1.0
                )
                if not message or not message.get("data"):
                    continue
                channel_name = message.get("channel")
                if isinstance(channel_name, bytes):
                    channel_name = channel_name.decode()
                if channel_name == REVOCATION_CHANNEL:
                    try:
                        event = json.loads(message["data"])
                    except (TypeError, ValueError):
                        continue
                    if user.token_id is not None and isinstance(event, dict) \
                            and event.get("credential_id") == str(user.token_id):
                        await websocket.close(
                            code=4001, reason="API token expired or revoked")
                        return
                    continue
                await websocket.send_text(message["data"])

        async def watch_disconnect() -> None:
            # The client never sends payloads; any frame (or the disconnect
            # exception) just tells us the socket is gone.
            while True:
                data = await websocket.receive_text()
                if len(data.encode("utf-8")) > WS_MAX_MESSAGE_BYTES:
                    await websocket.close(
                        code=1009, reason="Message too large"
                    )
                    return

        tasks = [asyncio.create_task(forward()), asyncio.create_task(watch_disconnect())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                exc = task.exception()
                if exc is not None and not isinstance(exc, WebSocketDisconnect):
                    logger.exception("Notifications WebSocket failed for %s", user.id, exc_info=exc)
        finally:
            for task in tasks:
                task.cancel()
            try:
                await pubsub.unsubscribe(channel, REVOCATION_CHANNEL)
                await pubsub.close()
            except Exception:
                logger.debug("Notifications pubsub cleanup failed", exc_info=True)
    finally:
        _unregister_ws(user.id)
