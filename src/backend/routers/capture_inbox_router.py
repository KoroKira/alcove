"""Capture inbox (#501): browser-session-only triage queue.

Mounted at ``/api/inbox``. Every capture (extension, PWA share
target, ``capture:write`` API token) lands here until the owner
validates or dismisses it; nothing an agent credential can reach
directly -- same boundary as agent approvals/journal (require_auth,
no API-token path), since triaging is the owner's own gesture.

The first page also carries a small, separately bounded
``source_proposals`` list (#506): non-duplicate entries from followed
RSS/Atom sources awaiting an explicit "Capturer" gesture
(``POST /api/sources/entries/{id}/capture``). They are not pads, so
they never enter the ``items``/keyset pagination above -- merged in
once, on the first page only, so paging through older captures never
repeats them.
"""

from typing import Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from application.capture_inbox import (
    MAX_BULK_ITEMS,
    agent_status,
    dismiss_items,
    list_inbox,
    resolve_inbox_items,
    set_agent_enabled,
)
from application.errors import ApplicationError
from application.principal import Principal
from application.source_feeds import pending_proposals
from database.database import get_session
from dependencies import UserSession, require_auth

capture_inbox_router = APIRouter(prefix="/api/inbox", tags=["Capture inbox"])


def _private_json(body: dict, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        jsonable_encoder(body), status_code=status_code,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


def _http_error(error: ApplicationError) -> HTTPException:
    return HTTPException(status_code=error.status_code, detail={
        "code": error.code, "message": error.message,
    })


@capture_inbox_router.get("")
async def get_inbox(
    cursor: Optional[str] = Query(default=None, max_length=512),
    limit: int = Query(default=20, ge=1, le=50),
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        result = await list_inbox(
            session, Principal(id=user.id), cursor=cursor, limit=limit)
    except ApplicationError as error:
        raise _http_error(error) from None
    if cursor is None:
        result = {
            **result,
            "source_proposals": await pending_proposals(session, Principal(id=user.id)),
        }
    return _private_json(result)


class ResolveBody(BaseModel):
    pad_ids: list[UUID] = Field(min_length=1, max_length=MAX_BULK_ITEMS)
    action: Literal["approve", "reject"]


@capture_inbox_router.post("/resolve")
async def resolve_inbox(
    body: ResolveBody,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        results = await resolve_inbox_items(
            session, Principal(id=user.id),
            pad_ids=body.pad_ids, action=body.action)
    except ApplicationError as error:
        raise _http_error(error) from None
    return _private_json({"results": results})


class DismissBody(BaseModel):
    pad_ids: list[UUID] = Field(min_length=1, max_length=MAX_BULK_ITEMS)


@capture_inbox_router.post("/dismiss")
async def dismiss_inbox(
    body: DismissBody,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    results = await dismiss_items(session, Principal(id=user.id), pad_ids=body.pad_ids)
    return _private_json({"results": results})


@capture_inbox_router.get("/agent")
async def get_agent_status(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    return _private_json(await agent_status(session, user.id))


class AgentToggleBody(BaseModel):
    enabled: bool


@capture_inbox_router.post("/agent")
async def set_agent_status(
    body: AgentToggleBody,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    result = await set_agent_enabled(session, Principal(id=user.id), body.enabled)
    return _private_json(result)
