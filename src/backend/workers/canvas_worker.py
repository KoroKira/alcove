import asyncio
import uuid
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Dict, Any, List, Optional, Tuple, Set
from uuid import UUID
from datetime import datetime

from database.database import async_session
from domain.json_types import JsonObject
from domain.pad import Pad
from domain.pad_schema import PadDataValidationError, enforce_pad_data
from workers.canvas_reconcile import ElementIndex, reconcile_elements

logger = logging.getLogger(__name__)

SAVE_INTERVAL = 30  # 30 seconds — save often so reloads never lose more than 30s

# Issue #55, structural lot: the worker used to reload the whole pad
# (DB row + Redis hash + json.loads of the full scene) and rewrite the
# whole cache blob (json.dumps) for EVERY realtime message — O(pad)
# per drag frame (~20 ms @5k elements, ~42 ms @10k, plus the full
# schema validation walk added by #27). Broadcasts were already
# element diffs; the cost was purely this load/rewrite cycle.
#
# The worker now holds the pad in memory while it processes its stream
# and flushes the cache on a short debounce. Safety rails:
# - Freshness token: every message first hmget's (updated_at,
#   canvas_rev) from the cache hash — two small fields, no scene.
#   Every non-worker writer either bumps updated_at and re-caches,
#   invalidates the cache, or both (REST CAS, pad_writes, rename/
#   tags/folder/theme/sharing/whitelist, version restore), so a token
#   mismatch means "someone else wrote": the in-memory state (and any
#   unflushed diffs) is dropped and the pad reloads exactly like the
#   old per-message path did — including its outcome for cache-only
#   edits racing a metadata write, which get_by_id already discarded.
# - Conditional flush: the debounced cache write is a Lua script that
#   only writes when (updated_at, canvas_rev) still match what this
#   state last saw, and bumps canvas_rev atomically. A peer process
#   flushing the same pad (API_WORKERS>1: every process consumes the
#   same stream, so it applied the same diffs) or an external writer
#   landing between check and write therefore makes the flush refuse
#   instead of clobbering; the state drops and reloads.
# - Flush points: debounce timer, periodic DB save, disconnect save,
#   graceful stop, and explicitly before SCENE_INIT is built for a
#   joining client (ws_router), so a joiner never receives a scene
#   older than the debounce window. A plain REST read can be up to
#   FLUSH_DEBOUNCE_SECONDS stale — it already read the cache ahead of
#   the DB; the canvas join path is the convergence-critical one.
# - Crash window: a process crash loses at most the debounce window
#   of diffs that peers have not re-sent (previously: diffs since the
#   last DB save were in Redis, so ~0). DB persistence cadence is
#   unchanged (30 s / disconnect / stop).
FLUSH_DEBOUNCE_SECONDS = 1.0
# Drop the in-memory copy after this long without a message (the pad
# task keeps running; the next message reloads). Bounds RAM for pads
# opened once and never closed.
STATE_IDLE_EVICT_SECONDS = 600.0

_FLUSH_LUA = """
local ts = redis.call('HGET', KEYS[1], 'updated_at')
if ts ~= ARGV[1] then return 0 end
local rev = redis.call('HGET', KEYS[1], 'canvas_rev') or ''
if rev ~= ARGV[2] then return 0 end
redis.call('HSET', KEYS[1], unpack(ARGV, 4))
redis.call('HSET', KEYS[1], 'canvas_rev', tostring((tonumber(rev) or 0) + 1))
redis.call('EXPIRE', KEYS[1], ARGV[3])
return 1
"""


@dataclass
class _PadState:
    """Worker-held pad copy + the cache token it is known to match."""

    pad: Pad
    token: str  # cache hash updated_at, raw string
    rev: str  # cache hash canvas_rev, raw string
    index: Optional[ElementIndex] = None
    dirty: bool = False
    generation: int = 0  # bumped per mutation; guards flush races
    last_activity: float = field(default_factory=time.monotonic)
    flush_handle: Optional[asyncio.TimerHandle] = None


class CanvasWorker:
    """
    Background worker that processes canvas updates from Redis streams.
    
    This worker can handle multiple pads dynamically.
    Uses singleton pattern for proper lifecycle management.
    """
    
    _instance = None
    
    @classmethod
    async def get_instance(cls) -> 'CanvasWorker':
        """Get or create a CanvasWorker instance."""
        if cls._instance is None:
            cls._instance = cls()
            await cls._instance.initialize()
        return cls._instance
    
    @classmethod
    async def shutdown_instance(cls) -> None:
        """Shutdown the singleton instance."""
        if cls._instance is not None:
            await cls._instance.stop()
            cls._instance = None
    
    def __init__(self):
        self._redis = None
        self.worker_id = str(uuid.uuid4())
        self._active_pads: Set[UUID] = set()
        self._pad_tasks: Dict[UUID, asyncio.Task] = {}
        self._last_processed_ids: Dict[UUID, str] = {}
        self._periodic_save_tasks: Dict[UUID, asyncio.Task] = {}
        self._states: Dict[UUID, _PadState] = {}
        self._state_locks: Dict[UUID, asyncio.Lock] = {}
    
    async def initialize(self) -> None:
        """Initialize the worker with Redis connection."""
        from cache import RedisClient
        self._redis = await RedisClient.get_instance()
    
    async def stop(self) -> None:
        """Stop the worker and all pad processing tasks."""
        print(f"Stopping Canvas worker {self.worker_id[:8]}")
        
        for pad_id in list(self._active_pads):
            await self.stop_processing_pad(pad_id, graceful=True)
        # States whose pad task already ended still hold unflushed diffs.
        for pad_id in list(self._states):
            await self.stop_processing_pad(pad_id, graceful=True)
    
    async def start_processing_pad(self, pad_id: UUID) -> bool:
        """Start processing updates for a specific pad."""
        if pad_id in self._active_pads:
            return True  # Already processing
            
        print(f"Worker {self.worker_id[:8]} starting to process pad {pad_id}")
        
        # Add to active pads and start task
        self._active_pads.add(pad_id)
        task = asyncio.create_task(self._process_pad_updates(pad_id))
        self._pad_tasks[pad_id] = task
        
        # Start periodic save task
        save_task = asyncio.create_task(self._periodic_save_to_db(pad_id))
        self._periodic_save_tasks[pad_id] = save_task
        
        # Set up task cleanup on completion
        def cleanup_task(task_ref):
            if pad_id in self._active_pads:
                self._active_pads.remove(pad_id)
            if pad_id in self._pad_tasks:
                del self._pad_tasks[pad_id]
        
        def cleanup_save_task(task_ref):
            if pad_id in self._periodic_save_tasks:
                del self._periodic_save_tasks[pad_id]
        
        task.add_done_callback(cleanup_task)
        save_task.add_done_callback(cleanup_save_task)
        return True
    
    async def stop_processing_pad(self, pad_id: UUID, graceful: bool = True) -> None:
        """Stop processing updates for a specific pad.

        Graceful: drain the stream task first (it processes remaining
        messages), then flush + final DB save, then drop the in-memory
        state. The old order saved before draining, so drained diffs
        only reached the cache; they now reach the DB too.
        Non-graceful: persist nothing — drop the state unflushed. The
        MCP write-note path relies on this to avoid resurrecting a
        stale canvas snapshot over a direct-SQL document write.
        """
        was_active = pad_id in self._active_pads
        if not was_active and pad_id not in self._states:
            return

        print(f"Worker {self.worker_id[:8]} stopping processing for pad {pad_id} {'gracefully' if graceful else ''}")
        self._active_pads.discard(pad_id)

        if pad_id in self._periodic_save_tasks:
            save_task = self._periodic_save_tasks.pop(pad_id)
            save_task.cancel()
            try:
                await save_task
            except asyncio.CancelledError:
                pass

        if pad_id in self._pad_tasks:
            task = self._pad_tasks.pop(pad_id)
            if graceful:
                try:
                    await asyncio.wait_for(task, timeout=10.0)
                    print(f"Gracefully stopped processing for pad {pad_id}")
                except asyncio.TimeoutError:
                    print(f"Timeout waiting for graceful shutdown of pad {pad_id}, forcing cancellation")
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                except asyncio.CancelledError:
                    pass
            else:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        if graceful:
            await self._save_pad(pad_id)
        self._drop_state(pad_id)
        self._state_locks.pop(pad_id, None)

        if was_active:
            await self._release_pad_worker(pad_id)

    async def _release_pad_worker(self, pad_id: UUID) -> None:
        """Release the worker assignment for a pad."""
        try:
            # Get the pad using proper session management and clear the worker assignment
            async with async_session() as session:
                pad = await Pad.get_by_id(session, pad_id)
                
                if pad and pad.worker_id == self.worker_id:
                    # Only clear if this worker is actually assigned to the pad
                    pad.worker_id = None
                    await pad.cache()
                    print(f"Released worker assignment for pad {pad_id}")
            
            # Clean up the in-memory tracking
            self._last_processed_ids.pop(pad_id, None)
            print(f"Cleaned up in-memory tracking for pad {pad_id}")
            
        except Exception as e:
            print(f"Error releasing worker assignment for pad {pad_id}: {e}")
    
    async def _process_pad_updates(self, pad_id: UUID) -> None:
        """Process updates for a specific pad."""
        stream_key = f"pad:stream:{pad_id}"
        last_id = "$"  # Only process new messages for this worker session
        
        try:
            while pad_id in self._active_pads:
                try:
                    # Read from Redis stream
                    # block=1000 (was 5000): lot D stops this task when the
                    # last client leaves; a 5 s block made every such
                    # stop (and any immediate rejoin) wait seconds.
                    streams = await self._redis.xread({stream_key: last_id}, count=10, block=1000)
                    
                    if not streams:
                        await asyncio.sleep(0)
                        continue
                        
                    stream_name, stream_messages = streams[0]
                    
                    for message_id, message_data in stream_messages:
                        try:
                            # Process the message
                            await self._process_message(pad_id, message_id, message_data)
                            
                            # Update last processed ID in memory
                            self._last_processed_ids[pad_id] = message_id.decode() if isinstance(message_id, bytes) else message_id
                        except Exception as e:
                            print(f"Error processing message for pad {pad_id}: {e}")
                            
                        # Update last ID
                        last_id = message_id
                except asyncio.CancelledError:
                    print(f"Processing task for pad {pad_id} was cancelled")
                    raise
                except Exception as e:
                    print(f"Error reading stream for pad {pad_id}: {e}")
                    await asyncio.sleep(1)
            
            # Graceful shutdown: process any remaining messages before exiting
            try:
                # Process any remaining messages with a shorter timeout
                streams = await self._redis.xread({stream_key: last_id}, count=50, block=1000)
                
                if streams:
                    stream_name, stream_messages = streams[0]
                    print(f"Processing {len(stream_messages)} remaining messages for pad {pad_id}")
                    
                    for message_id, message_data in stream_messages:
                        try:
                            await self._process_message(pad_id, message_id, message_data)
                            # Update last processed ID for final messages too
                            self._last_processed_ids[pad_id] = message_id.decode() if isinstance(message_id, bytes) else message_id
                        except Exception as e:
                            print(f"Error processing final message for pad {pad_id}: {e}")
                    
            except Exception as e:
                print(f"Error processing remaining messages for pad {pad_id}: {e}")
                
        except asyncio.CancelledError:
            print(f"Processing task for pad {pad_id} was cancelled")
        finally:
            print(f"Stopped processing updates for pad {pad_id}")
    
    async def _process_message(self, pad_id: UUID, message_id: bytes, message_data: Dict[bytes, bytes]) -> None:
        """Process a message from the Redis stream."""
        # Convert bytes keys/values to strings
        data = {}
        for k, v in message_data.items():
            key = k.decode() if isinstance(k, bytes) else k
            value = v.decode() if isinstance(v, bytes) else v
            
            # Parse 'data' field if it's JSON
            if key == 'data':
                try:
                    data[key] = json.loads(value)
                except json.JSONDecodeError:
                    data[key] = value
            else:
                data[key] = value
                
        message_type = data.get('type')
        message_data = data.get('data')
        
        if message_type == 'scene_update' and message_data:
            await self.handle_scene_update(
                pad_id=pad_id,
                data=message_data
            )
        elif message_type == 'appstate_update' and message_data:
            await self.handle_appstate_update(
                pad_id=pad_id,
                user_id=data.get('user_id'),
                data=message_data
            )
    
    # ── In-memory pad state (issue #55) ──────────────────────────────

    def _state_lock(self, pad_id: UUID) -> asyncio.Lock:
        if not hasattr(self, "_state_locks"):
            self._state_locks = {}
        lock = self._state_locks.get(pad_id)
        if lock is None:
            lock = self._state_locks[pad_id] = asyncio.Lock()
        return lock

    def _drop_state(self, pad_id: UUID) -> None:
        state = getattr(self, "_states", {}).pop(pad_id, None)
        if state is not None and state.flush_handle is not None:
            state.flush_handle.cancel()
            state.flush_handle = None

    def _rebuild_index(self, state: _PadState) -> None:
        elements = state.pad.data.get("elements") if isinstance(state.pad.data, dict) else None
        state.index = ElementIndex.build(elements)

    async def _read_token(self, pad_id: UUID) -> Tuple[Optional[str], Optional[str]]:
        values = await self._redis.hmget(f"pad:{pad_id}", "updated_at", "canvas_rev")
        token, rev = (values + [None, None])[:2]
        if isinstance(token, bytes):
            token = token.decode()
        if isinstance(rev, bytes):
            rev = rev.decode()
        return token, rev

    async def _load_state(self, pad_id: UUID) -> Tuple[Optional[Pad], Optional[_PadState]]:
        """Full load (the old per-message path), then keep the copy.

        Returns (pad, state); state is None when the pad must stay on
        the legacy per-message path: non-canvas pad, or no cache hash
        to token against (cache write failed / Redis unavailable).
        """
        async with async_session() as session:
            pad = await Pad.get_by_id(session, pad_id)
        if not pad:
            return None, None
        if getattr(pad, "pad_type", "canvas") != "canvas" or getattr(self, "_redis", None) is None:
            return pad, None
        try:
            token, rev = await self._read_token(pad_id)
            if token is None:
                return pad, None
            if rev is None:
                # Establish the revision baseline atomically so a later
                # invalidate+recache (rev field gone) is detectable.
                await self._redis.hsetnx(f"pad:{pad_id}", "canvas_rev", "0")
                token, rev = await self._read_token(pad_id)
                if token is None or rev is None:
                    return pad, None
        except Exception as e:
            logger.warning("Canvas state token read failed for pad %s: %s", pad_id, e)
            return pad, None
        state = _PadState(pad=pad, token=token, rev=rev)
        self._rebuild_index(state)
        self._states[pad_id] = state
        return pad, state

    async def _get_pad_state(self, pad_id: UUID) -> Tuple[Optional[Pad], Optional[_PadState]]:
        """Pad + state, reloading when an external writer moved the token."""
        if not hasattr(self, "_states"):
            # Worker built without __init__ (unit tests): legacy path.
            async with async_session() as session:
                return await Pad.get_by_id(session, pad_id), None
        state = self._states.get(pad_id)
        if state is not None:
            try:
                token, rev = await self._read_token(pad_id)
            except Exception as e:
                logger.warning("Canvas state freshness check failed for pad %s: %s", pad_id, e)
                token, rev = None, None
            if token == state.token and rev == state.rev:
                state.last_activity = time.monotonic()
                return state.pad, state
            # External write (or cache invalidation): drop and reload,
            # exactly what the per-message load used to observe.
            self._drop_state(pad_id)
        return await self._load_state(pad_id)

    def _mark_dirty(self, pad_id: UUID, state: _PadState) -> None:
        state.dirty = True
        state.generation += 1
        state.last_activity = time.monotonic()
        if state.flush_handle is None:
            loop = asyncio.get_running_loop()
            state.flush_handle = loop.call_later(
                FLUSH_DEBOUNCE_SECONDS,
                lambda: asyncio.ensure_future(self.flush_pad(pad_id)),
            )

    async def flush_pad(self, pad_id: UUID) -> bool:
        """Flush unflushed diffs to the cache now (e.g. before SCENE_INIT)."""
        if pad_id not in getattr(self, "_states", {}):
            return True
        async with self._state_lock(pad_id):
            return await self._flush_state_locked(pad_id) != "error"

    async def _flush_state_locked(self, pad_id: UUID) -> str:
        """Conditional cache flush. Returns flushed|clean|stale|error.

        stale: token moved under us — state dropped, cache untouched.
        error: Redis failure — state kept dirty, retry scheduled.
        Caller must hold the per-pad state lock.
        """
        state = getattr(self, "_states", {}).get(pad_id)
        if state is None:
            return "clean"
        if state.flush_handle is not None:
            state.flush_handle.cancel()
            state.flush_handle = None
        if not state.dirty:
            try:
                token, rev = await self._read_token(pad_id)
            except Exception as e:
                logger.warning("Canvas state freshness check failed for pad %s: %s", pad_id, e)
                return "error"
            if token == state.token and rev == state.rev:
                return "clean"
            self._drop_state(pad_id)
            return "stale"
        generation = state.generation
        mapping = state.pad.cache_mapping()
        pairs: List[str] = []
        for key, value in mapping.items():
            pairs.extend((key, value))
        try:
            result = await self._redis.eval(
                _FLUSH_LUA, 1, f"pad:{pad_id}",
                state.token, state.rev, str(Pad.CACHE_EXPIRY), *pairs,
            )
        except Exception as e:
            logger.warning("Canvas state flush failed for pad %s: %s", pad_id, e)
            if self._states.get(pad_id) is state and state.flush_handle is None:
                loop = asyncio.get_running_loop()
                state.flush_handle = loop.call_later(
                    FLUSH_DEBOUNCE_SECONDS,
                    lambda: asyncio.ensure_future(self.flush_pad(pad_id)),
                )
            return "error"
        if int(result) != 1:
            self._drop_state(pad_id)
            return "stale"
        state.rev = str(int(state.rev or 0) + 1)
        if state.generation == generation:
            state.dirty = False
        else:
            # A diff landed while the flush was in flight; it is not in
            # the mapping just written, so stay dirty and flush again.
            state.dirty = True
            if state.flush_handle is None:
                loop = asyncio.get_running_loop()
                state.flush_handle = loop.call_later(
                    FLUSH_DEBOUNCE_SECONDS,
                    lambda: asyncio.ensure_future(self.flush_pad(pad_id)),
                )
        return "flushed"

    async def handle_scene_update(
        self,
        pad_id: UUID,
        data: JsonObject
    ) -> None:
        """Handle a scene_update message from a client."""
        try:
            pad, state = await self._get_pad_state(pad_id)
            if not pad:
                print(f"Pad {pad_id} not found for scene update")
                return

            client_elements = data.get("elements", [])
            client_files = data.get("files", {})

            # Fast path (issue #55): indexed in-memory pad, diff of
            # element dicts, no files change. Skipping the full
            # enforce_pad_data walk is sound here: candidate differs
            # from the stored payload only by JSON-decoded element
            # dicts replacing/adding elements, which cannot introduce
            # a canvas envelope deviation (elements: list of objects)
            # that was not already in the stored payload; legacy
            # deviations elsewhere in the payload round-trip verbatim,
            # exactly as enforce's legacy tolerance would keep them.
            # Anything else (files, malformed envelope, unindexable
            # stored list) takes the legacy path below unchanged.
            if (
                state is not None
                and state.index is not None
                and isinstance(pad.data, dict)
                and state.index.elements is pad.data.get("elements")
                and isinstance(client_elements, list)
                and all(isinstance(el, dict) for el in client_elements)
                and not (client_files and client_files != pad.data.get("files", {}))
            ):
                if not client_elements:
                    return
                changed = state.index.apply(client_elements)
                if changed is None:
                    # New element or reorder: full merge, still in
                    # memory, then rebuild the index on the result.
                    reconciled, changed = reconcile_elements(
                        state.index.elements, client_elements)
                    pad.data["elements"] = reconciled
                    self._rebuild_index(state)
                if changed:
                    self._mark_dirty(pad_id, state)
                return

            if not isinstance(pad.data, dict):
                pad.data = {}
            candidate = dict(pad.data)

            # Update files if needed
            if client_files and client_files != candidate.get("files", {}):
                candidate["files"] = client_files

            # Reconcile elements if needed
            if client_elements:
                current_elements = candidate.get("elements", [])
                if not isinstance(current_elements, list):
                    current_elements = []
                if isinstance(client_elements, list) and all(
                    isinstance(el, dict) for el in client_elements
                ):
                    reconciled_elements, elements_changed = reconcile_elements(current_elements, client_elements)
                    if elements_changed:
                        candidate["elements"] = reconciled_elements
                else:
                    # Malformed envelope: let enforce_pad_data log
                    # and reject it below instead of crashing here.
                    candidate["elements"] = client_elements

            if candidate != pad.data:
                try:
                    enforce_pad_data(
                        "canvas", candidate, pad_id=pad_id,
                        existing=pad.data, source="canvas_worker",
                    )
                except PadDataValidationError:
                    return  # logged as pad_schema_rejected; drop update
                pad.data = candidate
                if state is not None:
                    self._rebuild_index(state)
                    self._mark_dirty(pad_id, state)
                else:
                    await pad.cache()

        except Exception as e:
            print(f"Error handling scene update for pad {pad_id}: {e}")

    async def handle_appstate_update(
        self,
        pad_id: UUID,
        user_id: str,
        data: JsonObject
    ) -> None:
        """Handle an appstate_update message from a client. Last writer wins for entire appState."""
        try:
            new_appstate = data.get("appState", {})

            if not new_appstate or not isinstance(new_appstate, dict):
                if new_appstate:
                    logger.warning(
                        "pad_schema_rejected pad_id=%s pad_type=canvas "
                        "source=canvas_worker issue_count=1 "
                        "issues=appState:dict_type", pad_id,
                    )
                return

            pad, state = await self._get_pad_state(pad_id)
            if not pad:
                print(f"Pad {pad_id} not found for appstate update")
                return

            # Update the user's appState (last writer wins - replace entirely)
            if not isinstance(pad.data, dict):
                pad.data = {}
            if not isinstance(pad.data.get("appState"), dict):
                if "appState" in pad.data:
                    # Legacy deviation: preserve it, skip this update.
                    logger.warning(
                        "pad_schema_legacy_deviation pad_id=%s "
                        "pad_type=canvas source=canvas_worker "
                        "issue_count=1 issues=appState:dict_type", pad_id,
                    )
                    return
                pad.data["appState"] = {}

            if pad.data["appState"].get(user_id) == new_appstate:
                return
            pad.data["appState"][user_id] = new_appstate

            if state is not None:
                self._mark_dirty(pad_id, state)
            else:
                await pad.cache()

        except Exception as e:
            print(f"Error handling appstate update for pad {pad_id}, user {user_id}: {e}")

    async def _periodic_save_to_db(self, pad_id: UUID) -> None:
        """Periodically save pad data to database every 5 minutes."""
        try:
            while pad_id in self._active_pads:
                await asyncio.sleep(SAVE_INTERVAL)
                
                # Only save if pad is still active
                if pad_id in self._active_pads:
                    await self._save_pad(pad_id)
                    # Bound RAM: an idle, clean in-memory copy is
                    # dropped; the next message reloads it.
                    state = self._states.get(pad_id)
                    if (
                        state is not None
                        and not state.dirty
                        and time.monotonic() - state.last_activity > STATE_IDLE_EVICT_SECONDS
                    ):
                        self._drop_state(pad_id)
                    
        except asyncio.CancelledError:
            print(f"Periodic save task for pad {pad_id} was cancelled")
        except Exception as e:
            print(f"Error in periodic save for pad {pad_id}: {e}")
    
    async def save_pad(self, pad_id: UUID) -> bool:
        """Public alias for immediate pad save (e.g. on WebSocket disconnect)."""
        return await self._save_pad(pad_id)

    async def _save_pad(self, pad_id: UUID) -> bool:
        """Save pad data using the Pad domain class.

        Flushes the in-memory state to the cache first so the load
        below (and therefore the DB row) includes unflushed diffs.
        A stale flush means an external writer won: state is dropped
        and the external version is what gets saved, as before. A
        flush error aborts the save rather than persisting a cache
        snapshot older than the in-memory diffs.
        """
        async with self._state_lock(pad_id):
            if pad_id in getattr(self, "_states", {}):
                status = await self._flush_state_locked(pad_id)
                if status == "error":
                    logger.error("Skipping save for pad %s: cache flush failed", pad_id)
                    return False
            try:
                async with async_session() as session:
                    pad = await Pad.get_by_id(session, pad_id)

                    if not pad:
                        logger.warning("Pad %s not found, skipping save", pad_id)
                        self._drop_state(pad_id)
                        return False

                    if pad.pad_type != "canvas":
                        logger.warning("Pad %s is %s, skipping canvas worker save", pad_id, pad.pad_type)
                        self._drop_state(pad_id)
                        return False

                    await pad.save(session)
                    await self._sync_to_local(pad)
                    await self._maybe_snapshot(session, pad)
            except Exception as e:
                logger.error("Error saving pad %s: %s", pad_id, e)
                return False

            # save() bumped updated_at and re-cached (preserving
            # canvas_rev): resync the state token so the next message
            # does not mistake our own save for an external write.
            state = getattr(self, "_states", {}).get(pad_id)
            if state is not None:
                try:
                    token, rev = await self._read_token(pad_id)
                except Exception:
                    token, rev = None, None
                if token is None or rev is None:
                    self._drop_state(pad_id)
                else:
                    state.token = token
                    state.rev = rev
                    state.pad.updated_at = pad.updated_at
            return True

    _save_counters: dict = {}

    async def _maybe_snapshot(self, session, pad) -> None:
        """Create a version snapshot every 5 canvas saves."""
        if getattr(pad, 'pad_type', 'canvas') != 'canvas':
            return
        pid = str(pad.id)
        count = self._save_counters.get(pid, 0) + 1
        self._save_counters[pid] = count
        if count % 5 == 0:
            try:
                from database.models.version_model import PadVersion
                await PadVersion.create(session, pad_id=pad.id, data=pad.data, pad_type='canvas', reason='auto')
            except Exception as e:
                logger.error("Snapshot failed for pad %s: %s", pad.id, e)

    async def _sync_to_local(self, pad: Any) -> None:
        """Write pad data to local SYNC_DIR as a .excalidraw file."""
        try:
            from config import SYNC_DIR
            if not SYNC_DIR:
                return
            os.makedirs(SYNC_DIR, exist_ok=True)
            safe_name = re.sub(r'[^\w\-]', '_', pad.display_name or 'untitled')
            filename = f"{safe_name}_{str(pad.id)[:8]}.excalidraw"
            path = os.path.join(SYNC_DIR, filename)
            data_str = json.dumps(pad.data, ensure_ascii=False, indent=2)
            loop = asyncio.get_running_loop()
            def _write():
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(data_str)
            await loop.run_in_executor(None, _write)
        except Exception as e:
            logger.error("Sync to local failed for pad %s: %s", pad.id, e)
