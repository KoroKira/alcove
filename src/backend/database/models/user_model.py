from typing import List, Optional, TYPE_CHECKING
from typing_extensions import TypedDict
from uuid import UUID
from datetime import datetime

from sqlalchemy import Column, ForeignKey, Index, String, UUID as SQLUUID, Boolean, select, update, delete, func, ARRAY, and_, or_, text
from sqlalchemy.dialects.postgresql import JSONB, array
from sqlalchemy.orm import relationship, Mapped, raiseload
from sqlalchemy.ext.asyncio import AsyncSession

from domain.folder_names import normalize_folder_names

from .base_model import Base, BaseModel, SCHEMA_NAME

if TYPE_CHECKING:
    from domain.pad import PadSummaryDict

    from .pad_model import PadStore


class UserStoreDict(TypedDict):
    """Wire shape returned by ``UserStore.to_dict``."""

    id: str
    username: str
    email: str
    email_verified: bool
    name: Optional[str]
    given_name: Optional[str]
    family_name: Optional[str]
    roles: List[str]
    folders: List[str]
    open_pads: List[str]
    last_selected_pad: Optional[str]
    active_workspace_id: Optional[str]
    created_at: str
    updated_at: str


class UserStoreUpdate(TypedDict, total=False):
    """Mutable columns accepted by ``UserStore.update``.

    Superset of ``domain.user.UserUpdate`` plus the store-only
    ``open_pads``/``folders`` columns updated internally.
    """

    username: str
    email: str
    email_verified: bool
    name: Optional[str]
    given_name: Optional[str]
    family_name: Optional[str]
    roles: List[str]
    folders: List[str]
    open_pads: List[UUID]
    last_selected_pad: Optional[UUID]
    active_workspace_id: Optional[UUID]


class UserStore(Base, BaseModel):
    """Combined model and repository for user storage"""
    __tablename__ = "users"
    __table_args__ = (
        Index("ix_users_username", "username"),
        Index("ix_users_email", "email"),
        {"schema": SCHEMA_NAME}
    )

    # Override the default id column to use Keycloak's UUID
    id = Column(SQLUUID(as_uuid=True), primary_key=True)

    # User-specific fields
    username = Column(String(254), nullable=False, unique=True)
    email = Column(String(254), nullable=False, unique=True)
    email_verified = Column(Boolean, nullable=False, default=False)
    name = Column(String(254), nullable=True)
    given_name = Column(String(254), nullable=True)
    family_name = Column(String(254), nullable=True)
    roles = Column(JSONB, nullable=False, default=[])
    # First-class library folders. Pad.folder still stores membership, while
    # this list lets empty folders survive and sync across devices.
    folders = Column(JSONB, nullable=False, default=list)
    open_pads = Column(ARRAY(SQLUUID(as_uuid=True)), nullable=False, default=[])
    last_selected_pad = Column(SQLUUID(as_uuid=True), nullable=True)
    # Workspace switcher selection (#62 lot 1). NULL = default workspace.
    active_workspace_id = Column(
        SQLUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.workspaces.id", ondelete="SET NULL"),
        nullable=True,
    )
    
    # Relationships
    # NEVER eager-load this collection (OOM 2026-12-19): lazy="selectin"
    # made every UserStore load (users/me, workspaces, pad/new, login,
    # export...) drag the owner's whole library, `data` included
    # (5,323 pads / 1.33 GiB of text for the real account); three
    # concurrent requests OOM-killed the backend. lazy="raise" turns
    # any accidental `.pads` access into a loud error instead of a
    # silent full-library load: query PadStore explicitly, projecting
    # only the columns needed (see get_open_pads). passive_deletes
    # lets the pads.owner_id ON DELETE CASCADE do the work when a user
    # row is deleted, without loading the collection first.
    pads: Mapped[List["PadStore"]] = relationship(
        "PadStore",
        # Explicit FK: pads.verified_by_id (#465) is a second FK to
        # users, the ownership path must stay unambiguous.
        foreign_keys="PadStore.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )

    def __repr__(self) -> str:
        return f"<UserStore(id='{self.id}', username='{self.username}', email='{self.email}')>"

    @classmethod
    async def create_user(
        cls,
        session: AsyncSession,
        id: UUID,
        username: str,
        email: str,
        email_verified: bool = False,
        name: Optional[str] = None,
        given_name: Optional[str] = None,
        family_name: Optional[str] = None,
        roles: List[str] = None,
        open_pads: List[UUID] = None,
        last_selected_pad: Optional[UUID] = None
    ) -> 'UserStore':
        """Create a new user"""
        user = cls(
            id=id,
            username=username,
            email=email,
            email_verified=email_verified,
            name=name,
            given_name=given_name,
            family_name=family_name,
            roles=roles or [],
            open_pads=open_pads or [],
            last_selected_pad=last_selected_pad
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user

    @classmethod
    async def get_by_id(cls, session: AsyncSession, user_id: UUID) -> Optional['UserStore']:
        """Get a user by ID"""
        stmt = select(cls).where(cls.id == user_id).options(raiseload(cls.pads))
        result = await session.execute(stmt)
        return result.scalars().first()

    @classmethod
    async def get_by_username(cls, session: AsyncSession, username: str) -> Optional['UserStore']:
        """Get a user by username"""
        stmt = select(cls).where(cls.username == username).options(raiseload(cls.pads))
        result = await session.execute(stmt)
        return result.scalars().first()

    @classmethod
    async def get_by_email(cls, session: AsyncSession, email: str) -> Optional['UserStore']:
        """Get a user by email"""
        stmt = select(cls).where(cls.email == email).options(raiseload(cls.pads))
        result = await session.execute(stmt)
        return result.scalars().first()

    @classmethod
    async def get_all(cls, session: AsyncSession) -> List['UserStore']:
        """Get all users (metadata only; pads are never loaded)"""
        stmt = select(cls).options(raiseload(cls.pads))
        result = await session.execute(stmt)
        return result.scalars().all()

    @classmethod
    async def get_open_pads(cls, session: AsyncSession, user_id: UUID) -> List["PadSummaryDict"]:
        """Get all pad IDs that the user has access to (both open pads and owned pads)"""
        from .pad_model import PadStore  # Import here to avoid circular imports
        
        # Ids only, never entities: this used to iterate ``user.pads``,
        # which (via the old selectin relationship) loaded every owned
        # pad's full ``data`` just to collect ids (OOM 2026-12-19).
        open_pads = (
            await session.execute(
                select(cls.open_pads).where(cls.id == user_id)
            )
        ).scalar_one_or_none()
        if open_pads is None and not (
            await session.execute(select(cls.id).where(cls.id == user_id))
        ).scalar_one_or_none():
            return []

        owned_pad_ids = list(
            (
                await session.execute(
                    select(PadStore.id).where(PadStore.owner_id == user_id)
                )
            ).scalars().all()
        )

        if isinstance(open_pads, str):
            # Legacy rows can carry the JSON text form; normalize to
            # UUIDs so the IN list below binds identically.
            import json as _json

            try:
                open_pads = [UUID(str(v)) for v in _json.loads(open_pads)]
            except (ValueError, TypeError):
                open_pads = []

        # Combine and deduplicate pad IDs
        all_pad_ids = list(set((open_pads or []) + owned_pad_ids))
        if not all_pad_ids:
            return []
        
        stmt = select(
            PadStore.id,
            PadStore.owner_id,
            PadStore.display_name,
            PadStore.created_at,
            PadStore.updated_at,
            PadStore.sharing_policy,
            PadStore.theme,
            PadStore.is_scratch,
            PadStore.pad_type,
            PadStore.tags,
            PadStore.folder,
            PadStore.thumbnail_url,
            PadStore.source_url,
        ).where(
            PadStore.id.in_(all_pad_ids)
        ).order_by(PadStore.created_at)

        result = await session.execute(stmt)
        pads = result.all()

        # Canonical serialization — same rules as Pad.to_dict (theme stays None
        # when there's no override). See database.pad_serialization.
        from database.pad_serialization import serialize_pad
        return [serialize_pad(pad) for pad in pads]

    async def save(self, session: AsyncSession) -> 'UserStore':
        """Save the current user state"""
        if self.id is None:
            session.add(self)
        await session.commit()
        await session.refresh(self)
        return self

    async def update(self, session: AsyncSession, data: UserStoreUpdate) -> 'UserStore':
        """Update user data"""
        for key, value in data.items():
            setattr(self, key, value)
        self.updated_at = datetime.now()
        return await self.save(session)

    async def delete(self, session: AsyncSession) -> bool:
        """Delete the user"""
        stmt = delete(self.__class__).where(self.__class__.id == self.id)
        result = await session.execute(stmt)
        await session.commit()
        return result.rowcount > 0

    def to_dict(self) -> UserStoreDict:
        """Convert to dictionary representation"""
        return {
            "id": str(self.id),
            "username": self.username,
            "email": self.email,
            "email_verified": self.email_verified,
            "name": self.name,
            "given_name": self.given_name,
            "family_name": self.family_name,
            "roles": self.roles,
            "folders": normalize_folder_names(self.folders),
            "open_pads": [str(pid) for pid in self.open_pads] if self.open_pads else [],
            "last_selected_pad": str(self.last_selected_pad) if self.last_selected_pad else None,
            "active_workspace_id": str(self.active_workspace_id) if self.active_workspace_id else None,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat()
        }

    async def remove_open_pad(self, session: AsyncSession, pad_id: UUID) -> 'UserStore':
        """Remove a pad from the user's open_pads list"""
        
        if pad_id in self.open_pads:
            pads = self.open_pads.copy()
            pads.pop(pads.index(pad_id))
            await self.update(session, {"open_pads": pads})

        return self

    async def set_last_selected_pad(self, session: AsyncSession, pad_id: UUID) -> 'UserStore':
        """Set the last selected pad for the user"""
        await self.update(session, {"last_selected_pad": pad_id})
        return self
