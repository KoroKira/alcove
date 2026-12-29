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

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from application.comments import (
    MAX_ANCHOR_CONTEXT_CHARS,
    MAX_ANCHOR_QUOTE_CHARS,
    MAX_BODY_CHARS,
    MAX_MENTIONS,
    CommentService,
)
from application.errors import ApplicationError
from application.highlights import Highlights
from database.database import get_session
from dependencies import UserSession, require_auth

comments_router = APIRouter()


class CommentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=MAX_BODY_CHARS)
    parent_id: Optional[UUID] = None
    anchor_id: Optional[str] = Field(default=None, max_length=200)
    anchor_label: Optional[str] = Field(default=None, max_length=200)
    # Text-selection anchor (#73): quote + context + source offsets,
    # validated as a whole by the service.
    anchor_quote: Optional[str] = Field(default=None, max_length=MAX_ANCHOR_QUOTE_CHARS + 64)
    anchor_prefix: Optional[str] = Field(default=None, max_length=MAX_ANCHOR_CONTEXT_CHARS + 64)
    anchor_suffix: Optional[str] = Field(default=None, max_length=MAX_ANCHOR_CONTEXT_CHARS + 64)
    anchor_start: Optional[int] = Field(default=None, ge=0)
    anchor_end: Optional[int] = Field(default=None, ge=0)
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
            anchor_quote=payload.anchor_quote,
            anchor_prefix=payload.anchor_prefix,
            anchor_suffix=payload.anchor_suffix,
            anchor_start=payload.anchor_start,
            anchor_end=payload.anchor_end,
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


class HighlightCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quote: str = Field(min_length=1, max_length=MAX_ANCHOR_QUOTE_CHARS)
    prefix: str = Field(max_length=MAX_ANCHOR_CONTEXT_CHARS)
    suffix: str = Field(max_length=MAX_ANCHOR_CONTEXT_CHARS)
    start: int = Field(ge=0, le=2147483647)
    end: int = Field(gt=0, le=2147483647)
    comment: str = Field(default="", max_length=1000)


@comments_router.get("/highlights/search")
async def search_highlights(
    q: str = Query("", max_length=120), page: int = Query(0, ge=0, le=100000),
    user: UserSession = Depends(require_auth), session: AsyncSession = Depends(get_session),
):
    return await Highlights(session).search(user, q, page)


@comments_router.get("/{pad_id}/highlights")
async def list_highlights(
    pad_id: UUID, user: UserSession = Depends(require_auth), session: AsyncSession = Depends(get_session),
):
    try:
        return await Highlights(session).list_pad(user, pad_id)
    except ApplicationError as error:
        raise _raise(error) from error


@comments_router.post("/{pad_id}/highlights", status_code=201)
async def create_highlight(
    pad_id: UUID, payload: HighlightCreate, user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    if not payload.quote.strip() or payload.end <= payload.start:
        raise HTTPException(422, "Invalid selection")
    try:
        return await Highlights(session).add(user, pad_id, payload)
    except ApplicationError as error:
        raise _raise(error) from error


@comments_router.delete("/{pad_id}/highlights/{highlight_id}")
async def retract_highlight(
    pad_id: UUID, highlight_id: UUID, user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await Highlights(session).retract(user, pad_id, highlight_id)
    except ApplicationError as error:
        raise _raise(error) from error
