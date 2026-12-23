"""Workspace membership rules (issue #62, strict lot).

Decision (Guilhem, 2026-12-16): **one pad = one workspace, strict**.
A pad is never shared between workspaces; ``pads.workspace_id`` is its
single home. Tags, links and the global ("Tous") search cover the
flexibility, so an unscoped session read stays the deliberate global
view, while every creation/move assigns exactly one workspace and
every scoped or credential-bound read is confined to it.

Isolation contract: a non-member must not learn that a workspace
exists, so every lookup here returns ``None`` for non-members and the
router answers 404. A member with an insufficient role gets 403.
Role hierarchy: owner > admin > editor > viewer.

``resolve_workspace_scope`` is the single gate every scoped read (pad
list, search, RAG, export, MCP) goes through when the caller supplies
a ``workspace_id`` or holds a workspace-bound credential. Scoping only
ever *narrows* the caller's existing readable set to pads assigned to
that workspace; workspace membership alone does not grant reading
another member's pad (the pad sharing rules of #63 still decide that).
``resolve_creation_workspace`` is the write-side twin: a new pad lands
in the explicitly requested workspace (editor role required), else in
the caller's active workspace when they can edit there, else in their
default workspace. It never returns ``None`` for a known user.
"""

from __future__ import annotations

from typing import Any, Optional
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from application.errors import PermissionDeniedError, ResourceNotFoundError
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


async def resolve_bound_scope(
    session: AsyncSession,
    user_id: UUID,
    requested: Optional[UUID],
    bound: Optional[UUID],
) -> Optional[UUID]:
    """Scope for a read that may carry a workspace-bound credential.

    A bound credential (MCP key / API token minted for one workspace)
    is confined to that workspace: no requested id means the bound
    one, a different requested id is the indistinguishable 404, and
    losing membership revokes the scope entirely. Unbound callers keep
    the optional-scope behaviour of ``resolve_workspace_scope``.
    """
    if bound is not None:
        if requested is not None and requested != bound:
            raise ResourceNotFoundError("Workspace not found")
        return await resolve_workspace_scope(session, user_id, bound)
    return await resolve_workspace_scope(session, user_id, requested)


def assert_pad_in_bound_workspace(bound: Optional[UUID], pad: Any) -> None:
    """404 (indistinguishable) when a bound credential touches a pad
    whose single home is another workspace. No-op when unbound."""
    if bound is not None and getattr(pad, "workspace_id", None) != bound:
        raise ResourceNotFoundError("Pad not found")


async def require_workspace_role(
    session: AsyncSession, user_id: UUID, workspace_id: UUID, minimum: str
) -> WorkspaceMemberStore:
    """Membership with at least ``minimum`` role.

    Non-member = 404 (existence not leaked); member below the role =
    403, matching the workspaces router.
    """
    found = await get_membership(session, workspace_id, user_id)
    if found is None:
        raise ResourceNotFoundError("Workspace not found")
    member = found[1]
    if ROLE_RANK[member.role] < ROLE_RANK[minimum]:
        raise PermissionDeniedError(f"Requires workspace role: {minimum}")
    return member


async def list_memberships(
    session: AsyncSession, user_id: UUID
) -> list[tuple[WorkspaceStore, WorkspaceMemberStore, int]]:
    # One query whatever the workspace count: the member count is a
    # correlated subquery (indexed on workspace_id), not one COUNT
    # round-trip per workspace at app mount.
    all_members = aliased(WorkspaceMemberStore)
    member_count = (
        select(func.count())
        .select_from(all_members)
        .where(all_members.workspace_id == WorkspaceStore.id)
        .correlate(WorkspaceStore)
        .scalar_subquery()
    )
    rows = (await session.execute(
        select(WorkspaceStore, WorkspaceMemberStore, member_count)
        .join(
            WorkspaceMemberStore,
            WorkspaceMemberStore.workspace_id == WorkspaceStore.id,
        )
        .where(WorkspaceMemberStore.user_id == user_id)
        .order_by(WorkspaceStore.is_default.desc(), WorkspaceStore.created_at)
    )).all()
    return [(ws, member, int(count or 0)) for ws, member, count in rows]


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
        # Strict repair: a pad with no home (created before the strict
        # lot, or by a path that missed assignment) joins the default
        # workspace instead of staying unassigned forever. Assignment
        # only, never a deletion; caller commits.
        await session.execute(
            update(PadStore)
            .where(PadStore.owner_id == user.id, PadStore.workspace_id.is_(None))
            .values(workspace_id=existing.id)
            .execution_options(synchronize_session=False)
        )
        if user.active_workspace_id is None:
            user.active_workspace_id = existing.id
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
        .execution_options(synchronize_session=False)
    )
    if user.active_workspace_id is None:
        user.active_workspace_id = ws.id
    await session.flush()
    return ws


async def resolve_creation_workspace(
    session: AsyncSession,
    user_id: UUID,
    workspace_id: Optional[UUID] = None,
    *,
    bound: Optional[UUID] = None,
) -> UUID:
    """The exactly-one workspace a new pad will live in (#62 strict).

    Precedence: a workspace-bound credential forces its workspace (a
    conflicting explicit id is the indistinguishable 404); an explicit
    id requires the editor role there; otherwise the caller's active
    workspace when they can edit in it; otherwise their default
    workspace (created + backfilled on first use). A viewer therefore
    never creates into a workspace they only read: the pad lands in
    their own default space instead of failing or leaking.
    Caller commits (``ensure_default_workspace`` may have written).
    """
    if bound is not None:
        if workspace_id is not None and workspace_id != bound:
            raise ResourceNotFoundError("Workspace not found")
        await require_workspace_role(session, user_id, bound, "editor")
        return bound
    if workspace_id is not None:
        await require_workspace_role(session, user_id, workspace_id, "editor")
        return workspace_id
    user = await UserStore.get_by_id(session, user_id)
    if user is None:
        # No local row yet (first-login race): the pad insert itself
        # would fail its owner FK, so surface the same 404 family
        # instead of inventing a workspace for a ghost.
        raise ResourceNotFoundError("User not found")
    if user.active_workspace_id is not None:
        found = await get_membership(session, user.active_workspace_id, user_id)
        if found is not None and ROLE_RANK[found[1].role] >= ROLE_RANK["editor"]:
            return user.active_workspace_id
    default = await ensure_default_workspace(session, user)
    return default.id
