"""Workspace membership rules (issue #62, lots 1-2).

Isolation contract: a non-member must not learn that a workspace
exists, so every lookup here returns ``None`` for non-members and the
router answers 404. A member with an insufficient role gets 403.
Role hierarchy: owner > admin > editor > viewer.

Lot 2 adds ``resolve_workspace_scope``: the single gate every scoped
read (pad list, search, RAG, export, MCP) goes through when the caller
supplies a ``workspace_id``. Scoping only ever *narrows* the caller's
existing readable set to pads assigned to that workspace; workspace
membership alone does not grant reading another member's pad (the pad
sharing rules of #63 still decide that). Without a workspace id the
pre-#62 behaviour is unchanged.
"""

from __future__ import annotations

from typing import Any, Optional
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from application.errors import ResourceNotFoundError
from database.models.pad_model import PadStore
from database.models.user_model import UserStore
from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore

ROLE_RANK = {"viewer": 1, "editor": 2, "admin": 3, "owner": 4}
DEFAULT_WORKSPACE_NAME = "Personnel"


def _iso(value):
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def serialize_workspace(ws: WorkspaceStore, role: str, member_count: int) -> dict[str, Any]:
    return {
        "id": str(ws.id),
        "name": ws.name,
        "description": ws.description,
        "owner_id": str(ws.owner_id) if ws.owner_id else None,
        "is_default": bool(ws.is_default),
        "role": role,
        "member_count": member_count,
        "created_at": _iso(ws.created_at),
        "updated_at": _iso(ws.updated_at),
    }


async def get_membership(
    session: AsyncSession, workspace_id: UUID, user_id: UUID
) -> Optional[tuple[WorkspaceStore, WorkspaceMemberStore]]:
    """(workspace, membership) for a member, ``None`` for anyone else."""
    row = (await session.execute(
        select(WorkspaceStore, WorkspaceMemberStore)
        .join(
            WorkspaceMemberStore,
            WorkspaceMemberStore.workspace_id == WorkspaceStore.id,
        )
        .where(
            WorkspaceStore.id == workspace_id,
            WorkspaceMemberStore.user_id == user_id,
        )
    )).first()
    return (row[0], row[1]) if row else None


async def resolve_workspace_scope(
    session: AsyncSession, user_id: UUID, workspace_id: Optional[UUID]
) -> Optional[UUID]:
    """Validate an optional workspace scope for a read (#62 lot 2).

    ``None`` means "no scoping" and is returned as-is (legacy
    behaviour). A supplied id must be a workspace the caller belongs
    to; anything else raises ``ResourceNotFoundError`` so non-members
    cannot distinguish "exists but not yours" from "does not exist",
    exactly like the lot 1 workspace API.
    """
    if workspace_id is None:
        return None
    if await get_membership(session, workspace_id, user_id) is None:
        raise ResourceNotFoundError("Workspace not found")
    return workspace_id


async def list_memberships(
    session: AsyncSession, user_id: UUID
) -> list[tuple[WorkspaceStore, WorkspaceMemberStore, int]]:
    rows = (await session.execute(
        select(WorkspaceStore, WorkspaceMemberStore)
        .join(
            WorkspaceMemberStore,
            WorkspaceMemberStore.workspace_id == WorkspaceStore.id,
        )
        .where(WorkspaceMemberStore.user_id == user_id)
        .order_by(WorkspaceStore.is_default.desc(), WorkspaceStore.created_at)
    )).all()
    out = []
    for ws, member in rows:
        count = await session.scalar(
            select(func.count()).select_from(WorkspaceMemberStore).where(
                WorkspaceMemberStore.workspace_id == ws.id
            )
        )
        out.append((ws, member, int(count or 0)))
    return out


async def ensure_default_workspace(
    session: AsyncSession, user: UserStore
) -> WorkspaceStore:
    """Return the user's default workspace, creating + backfilling it
    on first use (new accounts created after the #62 migration, or a
    user the migration could not see). Legacy pads the user owns and
    that belong to no workspace yet join the default one, mirroring
    the migration backfill. Caller commits.
    """
    existing = (await session.execute(
        select(WorkspaceStore).where(
            WorkspaceStore.owner_id == user.id,
            WorkspaceStore.is_default.is_(True),
        )
    )).scalar_one_or_none()
    if existing is not None:
        return existing
    ws = WorkspaceStore(
        name=DEFAULT_WORKSPACE_NAME, owner_id=user.id, is_default=True
    )
    session.add(ws)
    await session.flush()
    session.add(WorkspaceMemberStore(workspace_id=ws.id, user_id=user.id, role="owner"))
    await session.execute(
        update(PadStore)
        .where(PadStore.owner_id == user.id, PadStore.workspace_id.is_(None))
        .values(workspace_id=ws.id)
    )
    if user.active_workspace_id is None:
        user.active_workspace_id = ws.id
    await session.flush()
    return ws
