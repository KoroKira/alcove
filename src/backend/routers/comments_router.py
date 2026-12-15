"""Pad comments API (issue #73), mounted under /api/pad.

    GET    /api/pad/{pad_id}/comments
    POST   /api/pad/{pad_id}/comments
    PATCH  /api/pad/{pad_id}/comments/{comment_id}
    DELETE /api/pad/{pad_id}/comments/{comment_id}   (soft delete)
    POST   /api/pad/{pad_id}/comments/{comment_id}/resolve

Session-authenticated like the rest of the internal API; permissions,
mentions and notifications live in ``application.comments``. Demo mode
rejects the mutating verbs at the server boundary (services.demo_mode),
so no extra guard is needed here.
"""

from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from application.comments import MAX_BODY_CHARS, MAX_MENTIONS, CommentService
from application.errors import ApplicationError
from database.database import get_session
from dependencies import UserSession, require_auth

comments_router = APIRouter()


class CommentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=MAX_BODY_CHARS)
    parent_id: Optional[UUID] = None
    anchor_id: Optional[str] = Field(default=None, max_length=200)
    anchor_label: Optional[str] = Field(default=None, max_length=200)
    mention_user_ids: List[UUID] = Field(default_factory=list, max_length=MAX_MENTIONS)


class CommentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=MAX_BODY_CHARS)
    mention_user_ids: List[UUID] = Field(default_factory=list, max_length=MAX_MENTIONS)


class ResolveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolved: bool


def _raise(error: ApplicationError) -> HTTPException:
    return HTTPException(error.status_code, error.message)


@comments_router.get("/{pad_id}/comments")
async def list_comments(
    pad_id: UUID,
    include_resolved: bool = True,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await CommentService(session).list_threads(
            user, pad_id, include_resolved=include_resolved
        )
    except ApplicationError as error:
        raise _raise(error) from error


@comments_router.post("/{pad_id}/comments", status_code=201)
async def create_comment(
    pad_id: UUID,
    payload: CommentCreate,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await CommentService(session).create(
            user,
            pad_id,
            body=payload.body,
            parent_id=payload.parent_id,
            anchor_id=payload.anchor_id,
            anchor_label=payload.anchor_label,
            mention_user_ids=payload.mention_user_ids,
        )
    except ApplicationError as error:
        raise _raise(error) from error


@comments_router.patch("/{pad_id}/comments/{comment_id}")
async def update_comment(
    pad_id: UUID,
    comment_id: UUID,
    payload: CommentUpdate,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await CommentService(session).update(
            user, pad_id, comment_id,
            body=payload.body, mention_user_ids=payload.mention_user_ids,
        )
    except ApplicationError as error:
        raise _raise(error) from error


@comments_router.delete("/{pad_id}/comments/{comment_id}")
async def delete_comment(
    pad_id: UUID,
    comment_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await CommentService(session).delete(user, pad_id, comment_id)
    except ApplicationError as error:
        raise _raise(error) from error


@comments_router.post("/{pad_id}/comments/{comment_id}/resolve")
async def resolve_comment(
    pad_id: UUID,
    comment_id: UUID,
    payload: ResolveIn,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await CommentService(session).set_resolved(
            user, pad_id, comment_id, resolved=payload.resolved
        )
    except ApplicationError as error:
        raise _raise(error) from error
