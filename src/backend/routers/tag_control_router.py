"""Tag control (#491): browse/merge tags, pinned favorites, auto-tag rules.

Session-authenticated, scoped to the caller's own owner/workspace
boundary exactly like the rest of the pad API (``PadQueryService``'s
readable filter) -- a stranger or non-owner never sees another
user's tags, counts or rules. Every write goes through
``application.tag_control``, which itself writes a pad's tags only
through ``PadWriteService.update_metadata`` (same authorization and
optimistic concurrency as any other tag edit). No route here can
delete a pad.
"""

from __future__ import annotations

from typing import Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from application import tag_control
from application.errors import ApplicationError
from application.principal import Principal
from application.workspaces import resolve_workspace_scope
from database.database import get_session
from dependencies import UserSession, require_auth

tag_control_router = APIRouter(prefix="/api/tag-control", tags=["tag-control"])


def _http_error(error: Exception) -> HTTPException:
    if isinstance(error, ApplicationError):
        return HTTPException(status_code=error.status_code, detail=error.message)
    raise error


async def _scope(session: AsyncSession, user_id: UUID, workspace_id: Optional[UUID]) -> Optional[UUID]:
    try:
        return await resolve_workspace_scope(session, user_id, workspace_id)
    except ApplicationError:
        raise HTTPException(404, "Workspace not found") from None


class FavoriteRequest(BaseModel):
    pinned: bool


class MergePreviewRequest(BaseModel):
    source_tag: str = Field(max_length=50)
    target_tag: str = Field(max_length=50)
    workspace_id: Optional[UUID] = None


class MergeApplyRequest(BaseModel):
    source_tag: str = Field(max_length=50)
    target_tag: str = Field(max_length=50)
    workspace_id: Optional[UUID] = None
    reason: Optional[str] = Field(default=None, max_length=500)


class RuleCreateRequest(BaseModel):
    match_type: Literal["tag", "folder", "source_type"]
    match_value: str = Field(max_length=80)
    add_tag: str = Field(max_length=50)
    enabled: bool = True


class RuleUpdateRequest(BaseModel):
    match_type: Optional[Literal["tag", "folder", "source_type"]] = None
    match_value: Optional[str] = Field(default=None, max_length=80)
    add_tag: Optional[str] = Field(default=None, max_length=50)
    enabled: Optional[bool] = None


@tag_control_router.get("/tags")
async def list_tags_endpoint(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
    limit: int = 50,
    offset: int = 0,
):
    scope = await _scope(session, user.id, workspace_id)
    return await tag_control.list_tags(
        session, Principal(id=user.id), workspace_id=scope, limit=limit, offset=offset
    )


@tag_control_router.put("/tags/{tag}/favorite")
async def set_favorite_endpoint(
    tag: str,
    body: FavoriteRequest,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await tag_control.set_tag_favorite(
            session, Principal(id=user.id), tag, body.pinned
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@tag_control_router.post("/merge/preview")
async def preview_merge_endpoint(
    body: MergePreviewRequest,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    scope = await _scope(session, user.id, body.workspace_id)
    try:
        return await tag_control.preview_merge(
            session, Principal(id=user.id),
            source_tag=body.source_tag, target_tag=body.target_tag,
            workspace_id=scope,
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@tag_control_router.post("/merge/apply")
async def apply_merge_endpoint(
    body: MergeApplyRequest,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    scope = await _scope(session, user.id, body.workspace_id)
    try:
        return await tag_control.apply_merge(
            session, Principal(id=user.id),
            source_tag=body.source_tag, target_tag=body.target_tag,
            reason=body.reason, workspace_id=scope, idempotency_key=idempotency_key,
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@tag_control_router.get("/merge/operations")
async def list_operations_endpoint(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    limit: int = 20,
):
    return await tag_control.list_operations(session, Principal(id=user.id), limit=limit)


@tag_control_router.get("/merge/{operation_id}")
async def get_operation_endpoint(
    operation_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await tag_control.get_operation(session, Principal(id=user.id), operation_id)
    except ApplicationError as error:
        raise _http_error(error) from error


@tag_control_router.post("/merge/{operation_id}/undo")
async def undo_merge_endpoint(
    operation_id: UUID,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await tag_control.undo_merge(
            session, Principal(id=user.id), operation_id,
            idempotency_key=idempotency_key,
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@tag_control_router.get("/rules")
async def list_rules_endpoint(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    return await tag_control.list_rules(session, Principal(id=user.id))


@tag_control_router.post("/rules")
async def create_rule_endpoint(
    body: RuleCreateRequest,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await tag_control.create_rule(
            session, Principal(id=user.id),
            match_type=body.match_type, match_value=body.match_value,
            add_tag=body.add_tag, enabled=body.enabled,
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@tag_control_router.patch("/rules/{rule_id}")
async def update_rule_endpoint(
    rule_id: UUID,
    body: RuleUpdateRequest,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    changes = body.model_dump(exclude_unset=True)
    try:
        return await tag_control.update_rule(session, Principal(id=user.id), rule_id, changes)
    except ApplicationError as error:
        raise _http_error(error) from error


@tag_control_router.delete("/rules/{rule_id}")
async def delete_rule_endpoint(
    rule_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        await tag_control.delete_rule(session, Principal(id=user.id), rule_id)
    except ApplicationError as error:
        raise _http_error(error) from error
    return {"ok": True}
