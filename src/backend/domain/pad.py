from uuid import UUID
from typing import Any, Dict, List, Optional
from typing_extensions import NotRequired, TypedDict
from datetime import datetime
from redis import RedisError
from sqlalchemy import delete as sa_delete, select, update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession
import copy
import json

from cache import RedisClient
from database.models.pad_model import PadStore
from domain.pad_schema import PadContent


class PadSummaryDict(TypedDict):
    """Pad metadata wire shape (see database.pad_serialization.serialize_pad
    without data/whitelist/worker_id)."""

    id: str
    owner_id: str
    display_name: str
    created_at: Optional[str]
    updated_at: Optional[str]
    sharing_policy: str
    theme: Optional[str]
    is_scratch: bool
    pad_type: str
    tags: List[str]
    folder: Optional[str]
    thumbnail_url: Optional[str]
    source_url: Optional[str]
    source_type: Optional[str]
    source_author: Optional[str]
    source_transform: Optional[str]
    ingested_at: Optional[str]
    created_via: Optional[str]
    # NotRequired: serialize_pad always emits it, manual PadDict
    # constructors (template clone) may omit it = never verified.
    verification: NotRequired[Optional[dict]]
    workspace_id: NotRequired[Optional[str]]


class PadDict(PadSummaryDict):
    """Full pad wire shape returned by ``Pad.to_dict``."""

    data: Optional[PadContent]
    whitelist: List[str]
    worker_id: Optional[str]

from redis.asyncio import Redis as AsyncRedis

class Pad:
    """
    Domain entity representing a collaborative pad.

    This class contains the core business logic for pad manipulation,
    manages the collaboration state, and provides methods for Redis
    synchronization and database persistence.
    """
    
    # Cache expiration time in seconds (1 hour)
    CACHE_EXPIRY = 3600
    
    def __init__(
        self, 
        id: UUID, 
        owner_id: UUID, 
        display_name: str, 
        created_at: datetime,
        updated_at: datetime,
        store: PadStore,
        redis: AsyncRedis,
        data: Optional[PadContent] = None,
        sharing_policy: str = "private",
        whitelist: List[UUID] = None,
        worker_id: Optional[str] = None,
        theme: Optional[str] = None,
        is_scratch: bool = False,
        pad_type: str = "canvas",
        tags: List[str] = None,
        folder: Optional[str] = None,
        thumbnail_url: Optional[str] = None,
        source_url: Optional[str] = None,
        source_type: Optional[str] = None,
        source_author: Optional[str] = None,
        source_transform: Optional[str] = None,
        ingested_at: Optional[datetime] = None,
        created_via: Optional[str] = None,
        workspace_id: Optional[UUID] = None,
        verified_by_name: Optional[str] = None,
        verified_at: Optional[datetime] = None,
        verification_expires_at: Optional[datetime] = None,
        verified_version_id: Optional[UUID] = None,
        verification_stale_at: Optional[datetime] = None,
    ):
        self.id = id
        self.owner_id = owner_id
        self.display_name = display_name
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()
        self._store = store
        self._redis = redis
        self.data = data or {}
        self.sharing_policy = sharing_policy or "private"
        self.whitelist = whitelist or []
        self.worker_id = worker_id  # Cache-only field, not persisted to database
        self.theme = theme  # None = follow the app-wide theme
        self.is_scratch = is_scratch
        self.pad_type = pad_type or "canvas"
        self.tags = tags or []
        self.folder = folder or None
        self.thumbnail_url = thumbnail_url or None
        self.source_url = source_url or None
        # Provenance (#121) — managed by /card-meta targeted UPDATEs,
        # like thumbnail_url/source_url; never written by save().
        self.source_type = source_type or None
        self.source_author = source_author or None
        self.source_transform = source_transform or None
        self.ingested_at = ingested_at
        # Creation channel (#255): "agent" | "session" | None unknown.
        self.created_via = created_via or None
        # #62 strict: the pad's single home workspace.
        self.workspace_id = workspace_id
        # Dated verification (#465) facts, read-only here: written
        # only by application.pad_verification targeted UPDATEs and
        # the staleness trigger, never by save() -- a Redis-loaded
        # Pad carries None and must not erase a verification. The
        # authoritative read is the DB row (index page / verification
        # endpoint), like provenance above.
        self.verified_by_name = verified_by_name or None
        self.verified_at = verified_at
        self.verification_expires_at = verification_expires_at
        self.verified_version_id = verified_version_id
        self.verification_stale_at = verification_stale_at

    @classmethod
    async def create(
        cls,
        session: AsyncSession,
        owner_id: UUID,
        display_name: str,
        data: Optional[PadContent] = None,
        sharing_policy: str = "private",
        whitelist: List[UUID] = None,
        workspace_id: Optional[UUID] = None,
        created_via: Optional[str] = None,
    ) -> 'Pad':
        """Create a new pad with multi-user app state support.

        ``workspace_id=None`` resolves to the owner's active (else
        default) workspace in ``PadStore.create_pad`` — a new pad
        always has exactly one home (#62 strict).
        """
        # No explicit scene = a truly blank canvas: no elements, no
        # files, minimal per-user appState. This matches the API v1
        # creation path (application.pad_writes._initial_data) so the
        # same gesture yields the same pad on every channel. An
        # explicit scene (template clone) is deep-copied so callers
        # can never mutate the stored pad through their reference.
        source = data or {}
        pad_data = {
            "files": copy.deepcopy(source.get("files") or {}),
            "elements": copy.deepcopy(source.get("elements") or []),
            "appState": {
                str(owner_id): copy.deepcopy(source.get("appState") or {})
            }
        }
            
        store = await PadStore.create_pad(
            session=session,
            owner_id=owner_id,
            display_name=display_name,
            data=pad_data,
            sharing_policy=sharing_policy or "private",
            whitelist=whitelist or [],
            workspace_id=workspace_id,
            created_via=created_via
        )
        # Keep newly-created pads represented in the durable authorization
        # layer. Legacy fields remain populated for older clients.
        from application.membership import MembershipService

        await MembershipService(session).ensure_owner(store.id, owner_id)
        await session.commit()
        redis = await RedisClient.get_instance()
        pad = cls.from_store(store, redis)
        
        await pad.cache()
            
        return pad

    @classmethod
    async def from_redis(cls, redis: AsyncRedis, pad_id: UUID) -> Optional['Pad']:
        """Create a Pad instance from Redis cache data"""
        cache_key = f"pad:{pad_id}"
        
        try:
            if not await redis.exists(cache_key):
                return None
                
            cached_data = await redis.hgetall(cache_key)
            if not cached_data:
                return None
                
            pad_id = UUID(cached_data['id'])
            owner_id = UUID(cached_data['owner_id'])
            display_name = cached_data['display_name']
            data = json.loads(cached_data['data'])
            created_at = datetime.fromisoformat(cached_data['created_at'])
            updated_at = datetime.fromisoformat(cached_data['updated_at'])
            
            # Get sharing_policy and whitelist (or use defaults if not in cache)
            sharing_policy = cached_data.get('sharing_policy', 'private')
            whitelist_str = cached_data.get('whitelist', '[]')
            whitelist = [UUID(uid) for uid in json.loads(whitelist_str)] if whitelist_str else []
            # Get worker_id from cache (cache-only field)
            worker_id = cached_data.get('worker_id', None)
            theme = cached_data.get('theme') or None
            workspace_raw = cached_data.get('workspace_id') or None
            workspace_id = UUID(workspace_raw) if workspace_raw else None

            # Create a minimal PadStore instance
            store = PadStore(
                id=pad_id,
                owner_id=owner_id,
                display_name=display_name,
                data=data,
                created_at=created_at,
                updated_at=updated_at,
                sharing_policy=sharing_policy,
                whitelist=whitelist,
                workspace_id=workspace_id
            )

            return cls(
                id=pad_id,
                owner_id=owner_id,
                display_name=display_name,
                data=data,
                created_at=created_at,
                updated_at=updated_at,
                store=store,
                redis=redis,
                sharing_policy=sharing_policy,
                whitelist=whitelist,
                worker_id=worker_id,
                theme=theme,
                is_scratch=cached_data.get('is_scratch', 'false') == 'true',
                pad_type=cached_data.get('pad_type', 'canvas') or 'canvas',
                tags=json.loads(cached_data.get('tags', '[]')),
                folder=cached_data.get('folder') or None,
                created_via=cached_data.get('created_via') or None,
                workspace_id=workspace_id,
            )
        except (json.JSONDecodeError, KeyError, ValueError, RedisError) as e:
            return None
        except Exception as e:
            print(f"Unexpected error retrieving pad from cache: {str(e)}")
            return None

    @classmethod
    async def get_by_id(
        cls,
        session: AsyncSession,
        pad_id: UUID,
        *,
        fresh_store: Optional[PadStore] = None,
    ) -> Optional['Pad']:
        """Get a pad by ID, refreshing Redis whenever its DB version is stale."""
        store = fresh_store if fresh_store is not None else await PadStore.get_by_id(session, pad_id)
        if not store:
            return None

        redis = await RedisClient.get_instance()

        # Redis can outlive writes made by another app process or an older
        # code path. Compare its timestamp with the database row before using
        # cached content; otherwise a later CAS write rejects a fresh editor
        # with a misleading "modified elsewhere" conflict.
        pad = await cls.from_redis(redis, pad_id)
        if not pad or pad.updated_at != store.updated_at:
            pad = cls.from_store(store, redis)
            await pad.cache()

        # Only canvases use the collaborative canvas worker. Its periodic
        # persistence loop must never rewrite document/kanban/etc. timestamps
        # or data.
        if pad.pad_type == "canvas":
            await pad.ensure_worker()
        return pad

    @classmethod
    def from_store(cls, store: PadStore, redis: AsyncRedis) -> 'Pad':
        """Create a Pad instance from a store"""
        return cls(
            id=store.id,
            owner_id=store.owner_id,
            display_name=store.display_name,
            data=store.data,
            created_at=store.created_at,
            updated_at=store.updated_at,
            store=store,
            redis=redis,
            sharing_policy=store.sharing_policy or "private",
            whitelist=store.whitelist or [],
            theme=getattr(store, 'theme', None),
            is_scratch=getattr(store, 'is_scratch', False) or False,
            pad_type=getattr(store, 'pad_type', 'canvas') or 'canvas',
            tags=list(getattr(store, 'tags', None) or []),
            folder=getattr(store, 'folder', None) or None,
            thumbnail_url=getattr(store, 'thumbnail_url', None) or None,
            source_url=getattr(store, 'source_url', None) or None,
            source_type=getattr(store, 'source_type', None) or None,
            source_author=getattr(store, 'source_author', None) or None,
            source_transform=getattr(store, 'source_transform', None) or None,
            ingested_at=getattr(store, 'ingested_at', None),
            created_via=getattr(store, 'created_via', None) or None,
            workspace_id=getattr(store, 'workspace_id', None),
            verified_by_name=getattr(store, 'verified_by_name', None) or None,
            verified_at=getattr(store, 'verified_at', None),
            verification_expires_at=getattr(store, 'verification_expires_at', None),
            verified_version_id=getattr(store, 'verified_version_id', None),
            verification_stale_at=getattr(store, 'verification_stale_at', None),
        )

    async def save(self, session: AsyncSession) -> 'Pad':
        """Save the pad to the database and update cache"""
        self._store.display_name = self.display_name
        self._store.data = self.data
        self._store.sharing_policy = self.sharing_policy
        self._store.whitelist = self.whitelist
        self._store.theme = self.theme
        self._store.is_scratch = self.is_scratch
        self._store.pad_type = self.pad_type
        self._store.tags = self.tags
        self._store.folder = self.folder
        # workspace_id is deliberately NOT written here: moves go
        # through the workspace assign endpoint / metadata update
        # (targeted UPDATEs), so a stale Redis snapshot can never
        # silently re-home a pad (#62 strict).
        # thumbnail_url et source_url sont gérés exclusivement par les
        # endpoints /card-meta et /video-meta via des UPDATE SQL ciblés.
        # NE PAS les écraser ici — un Pad chargé du cache Redis peut avoir
        # ces champs à None sans que ça veuille dire "on efface".
        self._store = await self._store.save(session)

        # Cache the returned metadata too (e.g. a concurrent workspace move).
        fresh = Pad.from_store(self._store, self._redis)
        for field in ("updated_at", "display_name", "sharing_policy", "whitelist",
                      "theme", "is_scratch", "pad_type", "tags", "folder",
                      "workspace_id", "created_via", "thumbnail_url", "source_url",
                      "verified_by_name", "verified_at",
                      "verification_expires_at", "verified_version_id",
                      "verification_stale_at"):
            setattr(self, field, getattr(fresh, field))

        await self.cache()
        return self

    async def _targeted_update(self, session: AsyncSession, **column_values: Any) -> None:
        """Persist only the given columns via a raw SQL UPDATE.

        A Pad built via get_by_id() may have come straight from the
        Redis cache, whose data snapshot can lag behind the DB if a
        concurrent edit landed after that cache entry was written.
        Renaming, toggling sharing, or editing the whitelist/tags must
        never roll the pad content back to that lagging snapshot (the
        exact failure reported as "AI rename deleted my pad content"),
        so metadata-only edits write only their own columns and then
        invalidate the cache instead of re-caching a stale value.
        """
        stmt = sa_update(PadStore).where(PadStore.id == self.id).values(**column_values)
        await session.execute(stmt)
        await session.commit()
        await self.invalidate_cache()

    async def rename(self, session: AsyncSession, new_display_name: str) -> 'Pad':
        """Rename the pad by updating its display name"""
        self.display_name = new_display_name
        self.updated_at = datetime.now()
        await self._targeted_update(session, display_name=new_display_name, updated_at=self.updated_at)
        return self

    async def update_tags(self, session: AsyncSession, tags: List[str]) -> 'Pad':
        """Replace the pad's tags. Same targeted-UPDATE rationale as rename()."""
        self.tags = tags
        self.updated_at = datetime.now()
        await self._targeted_update(session, tags=tags, updated_at=self.updated_at)
        return self

    async def update_folder(self, session: AsyncSession, folder: Optional[str]) -> 'Pad':
        """Move the pad to (or out of, with None) a folder. Same targeted-UPDATE rationale as rename()."""
        self.folder = folder
        self.updated_at = datetime.now()
        await self._targeted_update(session, folder=folder, updated_at=self.updated_at)
        return self

    async def update_theme(self, session: AsyncSession, theme: Optional[str]) -> 'Pad':
        """Set the pad's forced theme (None = follow the app-wide theme). Same targeted-UPDATE rationale as rename()."""
        self.theme = theme
        self.updated_at = datetime.now()
        await self._targeted_update(session, theme=theme, updated_at=self.updated_at)
        return self

    async def delete(self, session: AsyncSession) -> bool:
        """Move the pad to trash and evict its live cache/worker state."""
        await self.release_worker()
        
        success = await self._store.delete(session)
        if success:
            await self.invalidate_cache()
        else:
            print(f"Failed to delete pad {self.id} from database")
            return False

        print(f"Moved pad {self.id} to trash and evicted its cache")
        return success

    def cache_mapping(self) -> Dict[str, str]:
        """The Redis hash fields cache() writes for this pad.

        Split out so the canvas worker can write the exact same mapping
        through its conditional (Lua) flush without duplicating the
        field list (issue #55). Extra hash fields written by others
        (e.g. the worker's canvas_rev) are preserved by hset.
        """
        return {
            'id': str(self.id),
            'owner_id': str(self.owner_id),
            'display_name': self.display_name,
            # Compact separators: this blob is rewritten on every realtime
            # scene update; default separators pad it by ~10% (issue #55).
            'data': json.dumps(self.data, separators=(',', ':')),
            'created_at': self.created_at.isoformat(),
            'updated_at': self.updated_at.isoformat(),
            'sharing_policy': self.sharing_policy,
            'whitelist': json.dumps([str(uid) for uid in self.whitelist]) if self.whitelist else '[]',
            'worker_id': self.worker_id or '',  # Cache-only field
            'theme': self.theme or '',  # empty string sentinel for "no override" (Redis hash can't store None)
            'is_scratch': 'true' if self.is_scratch else 'false',
            'pad_type': self.pad_type or 'canvas',
            'tags': json.dumps(self.tags or []),
            'folder': self.folder or '',  # Redis hash can't store None
            'workspace_id': str(self.workspace_id) if self.workspace_id else '',
            'created_via': self.created_via or '',  # #255, empty = unknown
        }

    async def cache(self) -> None:
        """Cache the pad data in Redis using hash structure"""
        cache_key = f"pad:{self.id}"
        cache_data = self.cache_mapping()
        try:
            async with self._redis.pipeline() as pipe:
                await pipe.hset(cache_key, mapping=cache_data)
                await pipe.expire(cache_key, self.CACHE_EXPIRY)
                await pipe.execute()
        except Exception as e:
            print(f"Error caching pad {self.id}: {str(e)}")

    async def invalidate_cache(self) -> None:
        """Remove the pad from Redis cache"""
        cache_key = f"pad:{self.id}"
        await self._redis.delete(cache_key)

    async def set_sharing_policy(self, session: AsyncSession, policy: str, actor_id: UUID | None = None) -> 'Pad':
        from application.membership import MembershipService
        from application.principal import Principal

        store = await MembershipService(session).set_policy(
            Principal(id=actor_id or self.owner_id), self.id, policy
        )
        self.sharing_policy = store.sharing_policy
        self.whitelist = list(store.whitelist or [])
        await self.invalidate_cache()
        return self

    async def add_to_whitelist(self, session: AsyncSession, user_id: UUID, actor_id: UUID | None = None) -> 'Pad':
        from application.membership import MembershipService
        from application.principal import Principal

        await MembershipService(session).add_member(
            Principal(id=actor_id or self.owner_id), self.id, user_id, "editor"
        )
        if user_id not in self.whitelist:
            self.whitelist.append(user_id)
        await self.invalidate_cache()
        return self

    async def remove_from_whitelist(self, session: AsyncSession, user_id: UUID, actor_id: UUID | None = None) -> 'Pad':
        from application.membership import MembershipService
        from application.principal import Principal

        await MembershipService(session).remove_member(
            Principal(id=actor_id or self.owner_id), self.id, user_id
        )
        self.whitelist = [uid for uid in self.whitelist if uid != user_id]
        await self.invalidate_cache()
        return self

    def can_access(self, user_id: UUID) -> bool:
        """Check if a user can access the pad"""
        if self.owner_id == user_id:
            return True
        if self.sharing_policy == "public":
            return True
        if self.sharing_policy == "whitelist":
            return user_id in self.whitelist
        return False

    async def ensure_worker(self) -> bool:
        """Ensure a worker is assigned to this pad and processing updates"""
        from workers.canvas_worker import CanvasWorker
        
        # If we already have a worker assigned, check if it's still active
        if self.worker_id and self.worker_id.strip():
            # TODO: Add worker health check if needed
            return True
            
        # Get the canvas worker instance and assign it to this pad
        canvas_worker = await CanvasWorker.get_instance()
        success = await canvas_worker.start_processing_pad(self.id)
        
        if success:
            self.worker_id = canvas_worker.worker_id
            # Update cache with new worker assignment
            await self.cache()
            print(f"Assigned worker {self.worker_id[:8]} to pad {self.id}")
            return True
        else:
            print(f"Failed to assign worker to pad {self.id}")
            return False

    async def assign_worker(self, worker_id: str) -> None:
        """Assign a specific worker to this pad (cache-only)"""
        self.worker_id = worker_id
        await self.cache()

    async def release_worker(self) -> None:
        """Release the worker from this pad"""
        if self.worker_id:
            from workers.canvas_worker import CanvasWorker
            canvas_worker = await CanvasWorker.get_instance()
            await canvas_worker.stop_processing_pad(self.id)
            
            old_worker_id = self.worker_id
            self.worker_id = None
            await self.cache()
            print(f"Released worker {old_worker_id[:8]} from pad {self.id}")

    async def get_connected_users(self) -> List[Dict[str, str]]:
        """Get all connected users from the pad users hash as a list of dicts with user_id and username."""
        key = f"pad:users:{self.id}"
        try:
            # Get all users from the hash
            all_users = await self._redis.hgetall(key)
            
            # Convert to list of dicts with user_id and username
            connected_users = []
            for user_id, user_data_str in all_users.items():
                user_id_str = user_id.decode() if isinstance(user_id, bytes) else user_id
                user_data = json.loads(user_data_str.decode() if isinstance(user_data_str, bytes) else user_data_str)
                connected_users.append({
                    "user_id": user_id_str,
                    "username": user_data["username"]
                })
            
            return connected_users
        except Exception as e:
            print(f"Error getting connected users from Redis for pad {self.id}: {e}")
            return []

    def to_dict(self) -> PadDict:
        """Convert to dictionary representation (canonical shape — see
        database.pad_serialization.serialize_pad, the single source of truth)."""
        from database.pad_serialization import serialize_pad
        return serialize_pad(
            self,
            include_data=True,
            include_whitelist=True,
            worker_id=self.worker_id,
        )
