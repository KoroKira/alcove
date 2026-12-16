"""Multi-workspace API (issue #62, lots 1-2): CRUD, members, switcher.

Mounted at ``/api/workspaces``. The legacy Coder integration keeps
``/api/workspace`` (singular) untouched.

Isolation: non-members always get 404 (existence is not leaked);
members with an insufficient role get 403. Lot 2 scopes the existing
pad/search/RAG/export/MCP reads when the caller supplies a
``workspace_id`` (see ``application.workspaces.resolve_workspace_scope``);
without one, behaviour is unchanged. This router scopes the workspace
API itself, workspace pad listing/assignment, and the persisted
active-workspace selection.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from application.workspaces import (
    ROLE_RANK,
    ensure_default_workspace,
    get_membership,
    list_memberships,
    serialize_workspace,
)
from database.database import get_session
from database.models.pad_model import PadStore
from database.models.user_model import UserStore
from database.models.workspace_model import (
    WORKSPACE_ROLES,
    WorkspaceMemberStore,
    WorkspaceStore,
)
from dependencies import UserSession, require_auth

workspaces_router = APIRouter()


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: Optional[str] = Field(default=None, max_length=500)


class WorkspacePatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    description: Optional[str] = Field(default=None, max_length=500)


class MemberIn(BaseModel):
    user_id: Optional[UUID] = None
    email: Optional[str] = Field(default=None, max_length=254)
    role: str = "viewer"


class MemberPatch(BaseModel):
    role: str


async def _current_user(session: AsyncSession, user: UserSession) -> UserStore:
    row = await UserStore.get_by_id(session, user.id)
    if row is None:
        # Authenticated via Keycloak but no local row yet (first login
        # races the user sync): create the minimal row so the default
        # workspace can exist, mirroring domain.user creation fields.
        username = getattr(user, "username", "") or str(user.id)
        email = getattr(user, "email", "") or f"{user.id}@unknown.local"
        row = UserStore(id=user.id, username=username, email=email)
        session.add(row)
        await session.flush()
    return row


async def _member_or_404(session, workspace_id, user_id):
    found = await get_membership(session, workspace_id, user_id)
    if found is None:
        raise HTTPException(404, "Workspace not found")
    return found


def _require_role(member: WorkspaceMemberStore, minimum: str) -> None:
    if ROLE_RANK[member.role] < ROLE_RANK[minimum]:
        raise HTTPException(403, f"Requires workspace role: {minimum}")


async def _member_count(session, workspace_id) -> int:
    return int(await session.scalar(
        select(func.count()).select_from(WorkspaceMemberStore).where(
            WorkspaceMemberStore.workspace_id == workspace_id
        )
    ) or 0)


@workspaces_router.get("")
async def list_workspaces(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    me = await _current_user(session, user)
    await ensure_default_workspace(session, me)
    await session.commit()
    rows = await list_memberships(session, me.id)
    return {
        "workspaces": [
            serialize_workspace(ws, member.role, count) for ws, member, count in rows
        ],
        "active_workspace_id": str(me.active_workspace_id) if me.active_workspace_id else None,
    }


@workspaces_router.post("", status_code=201)
async def create_workspace(
    payload: WorkspaceIn,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    me = await _current_user(session, user)
    await ensure_default_workspace(session, me)
    ws = WorkspaceStore(
        name=payload.name.strip(),
        description=payload.description,
        owner_id=me.id,
        is_default=False,
    )
    if not ws.name:
        raise HTTPException(422, "Workspace name must not be blank")
    session.add(ws)
    await session.flush()
    session.add(WorkspaceMemberStore(workspace_id=ws.id, user_id=me.id, role="owner"))
    me.active_workspace_id = ws.id
    await session.commit()
    await session.refresh(ws)
    return serialize_workspace(ws, "owner", 1)


@workspaces_router.get("/{workspace_id}")
async def get_workspace(
    workspace_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    ws, member = await _member_or_404(session, workspace_id, user.id)
    return serialize_workspace(ws, member.role, await _member_count(session, ws.id))


@workspaces_router.patch("/{workspace_id}")
async def update_workspace(
    workspace_id: UUID,
    payload: WorkspacePatch,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    ws, member = await _member_or_404(session, workspace_id, user.id)
    _require_role(member, "admin")
    if payload.name is not None:
        name = payload.name.strip()
        if not name:
            raise HTTPException(422, "Workspace name must not be blank")
        ws.name = name
    if payload.description is not None:
        ws.description = payload.description
    await session.commit()
    await session.refresh(ws)
    return serialize_workspace(ws, member.role, await _member_count(session, ws.id))


@workspaces_router.delete("/{workspace_id}", status_code=204)
async def delete_workspace(
    workspace_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    ws, member = await _member_or_404(session, workspace_id, user.id)
    _require_role(member, "owner")
    if ws.is_default:
        raise HTTPException(409, "The default workspace cannot be deleted")
    # Pads are never deleted with a workspace: they fall back to
    # unassigned (legacy) and keep working through the existing APIs.
    await session.execute(
        update(PadStore).where(PadStore.workspace_id == ws.id).values(workspace_id=None)
    )
    await session.execute(
        update(UserStore).where(UserStore.active_workspace_id == ws.id)
        .values(active_workspace_id=None)
    )
    await session.execute(
        delete(WorkspaceMemberStore).where(WorkspaceMemberStore.workspace_id == ws.id)
    )
    await session.delete(ws)
    await session.commit()
    return None


@workspaces_router.post("/{workspace_id}/activate")
async def activate_workspace(
    workspace_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    ws, member = await _member_or_404(session, workspace_id, user.id)
    me = await _current_user(session, user)
    me.active_workspace_id = ws.id
    await session.commit()
    return {"active_workspace_id": str(ws.id), "role": member.role}


@workspaces_router.get("/{workspace_id}/members")
async def list_members(
    workspace_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    ws, _member = await _member_or_404(session, workspace_id, user.id)
    rows = (await session.execute(
        select(WorkspaceMemberStore, UserStore.username, UserStore.email, UserStore.name)
        .join(UserStore, UserStore.id == WorkspaceMemberStore.user_id)
        .where(WorkspaceMemberStore.workspace_id == ws.id)
        .order_by(WorkspaceMemberStore.created_at)
    )).all()
    return {
        "members": [
            {
                "user_id": str(m.user_id),
                "username": username,
                "email": email,
                "name": name,
                "role": m.role,
            }
            for m, username, email, name in rows
        ]
    }


@workspaces_router.post("/{workspace_id}/members", status_code=201)
async def add_member(
    workspace_id: UUID,
    payload: MemberIn,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    ws, member = await _member_or_404(session, workspace_id, user.id)
    _require_role(member, "admin")
    if payload.role not in WORKSPACE_ROLES or payload.role == "owner":
        raise HTTPException(422, "Role must be admin, editor or viewer")
    if payload.role == "admin" and member.role != "owner":
        raise HTTPException(403, "Only the owner can grant the admin role")
    target = None
    if payload.user_id is not None:
        target = await UserStore.get_by_id(session, payload.user_id)
    elif payload.email:
        target = await UserStore.get_by_email(session, payload.email.strip().lower())
    if target is None:
        raise HTTPException(404, "User not found")
    already = await get_membership(session, ws.id, target.id)
    if already is not None:
        raise HTTPException(409, "User is already a member")
    row = WorkspaceMemberStore(workspace_id=ws.id, user_id=target.id, role=payload.role)
    session.add(row)
    await session.commit()
    return {"user_id": str(target.id), "role": payload.role}


@workspaces_router.patch("/{workspace_id}/members/{member_user_id}")
async def update_member_role(
    workspace_id: UUID,
    member_user_id: UUID,
    payload: MemberPatch,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    ws, member = await _member_or_404(session, workspace_id, user.id)
    _require_role(member, "admin")
    if payload.role not in WORKSPACE_ROLES or payload.role == "owner":
        raise HTTPException(422, "Role must be admin, editor or viewer")
    target = await get_membership(session, ws.id, member_user_id)
    if target is None:
        raise HTTPException(404, "Member not found")
    target_member = target[1]
    if target_member.role == "owner":
        raise HTTPException(409, "The owner role cannot be changed")
    if member.role != "owner" and (
        target_member.role == "admin" or payload.role == "admin"
    ):
        raise HTTPException(403, "Only the owner can manage admin members")
    target_member.role = payload.role
    await session.commit()
    return {"user_id": str(member_user_id), "role": payload.role}


@workspaces_router.delete("/{workspace_id}/members/{member_user_id}", status_code=204)
async def remove_member(
    workspace_id: UUID,
    member_user_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    ws, member = await _member_or_404(session, workspace_id, user.id)
    target = await get_membership(session, ws.id, member_user_id)
    if target is None:
        raise HTTPException(404, "Member not found")
    target_member = target[1]
    leaving = member_user_id == user.id
    if not leaving:
        _require_role(member, "admin")
        if member.role != "owner" and ROLE_RANK[target_member.role] >= ROLE_RANK["admin"]:
            raise HTTPException(403, "Only the owner can remove admin members")
    if target_member.role == "owner":
        raise HTTPException(409, "The owner cannot leave or be removed")
    await session.delete(target_member)
    await session.execute(
        update(UserStore).where(
            UserStore.id == member_user_id,
            UserStore.active_workspace_id == ws.id,
        ).values(active_workspace_id=None)
    )
    await session.commit()
    return None


@workspaces_router.get("/{workspace_id}/pads")
async def list_workspace_pads(
    workspace_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Pads assigned to this workspace. Members only; the main
    pad/search/RAG reads scope the same way when given a workspace_id."""
    ws, _member = await _member_or_404(session, workspace_id, user.id)
    rows = (await session.execute(
        select(
            PadStore.id, PadStore.display_name, PadStore.owner_id,
            PadStore.pad_type, PadStore.updated_at,
        )
        .where(PadStore.workspace_id == ws.id, PadStore.deleted_at.is_(None))
        .order_by(PadStore.updated_at.desc())
    )).all()
    return {
        "pads": [
            {
                "id": str(r.id),
                "display_name": r.display_name,
                "owner_id": str(r.owner_id),
                "pad_type": r.pad_type,
                "updated_at": (
                    r.updated_at.isoformat()
                    if hasattr(r.updated_at, "isoformat")
                    else (str(r.updated_at) if r.updated_at else None)
                ),
            }
            for r in rows
        ]
    }


@workspaces_router.post("/{workspace_id}/pads/{pad_id}")
async def assign_pad(
    workspace_id: UUID,
    pad_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Move one of your own pads into a workspace you can edit in."""
    ws, member = await _member_or_404(session, workspace_id, user.id)
    _require_role(member, "editor")
    pad = (await session.execute(
        select(PadStore).where(PadStore.id == pad_id, PadStore.owner_id == user.id)
    )).scalar_one_or_none()
    if pad is None:
        raise HTTPException(404, "Pad not found")
    pad.workspace_id = ws.id
    await session.commit()
    return {"pad_id": str(pad.id), "workspace_id": str(ws.id)}
