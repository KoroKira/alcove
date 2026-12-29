"""Followed sources (#506): browser-session-only CRUD + digest.

Mounted at ``/api/sources``. Same boundary as the capture inbox and
webhooks (require_auth, no API-token path): following a source and
reading its digest are the owner's own gesture, never something an
agent credential reaches directly.
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from application.errors import ApplicationError
from application.principal import Principal
from application.source_feeds import (
    capture_entry,
    check_source_now,
    create_source,
    delete_source,
    global_digest,
    list_sources,
    source_digest,
    update_source,
)
from database.database import get_session
from dependencies import UserSession, require_auth
from services.source_feeds import DIGEST_MAX_ITEMS, MAX_SOURCES_PER_OWNER

source_feeds_router = APIRouter(prefix="/api/sources", tags=["Sources"])


def _private_json(body: dict, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        jsonable_encoder(body), status_code=status_code,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


def _http_error(error: ApplicationError) -> HTTPException:
    return HTTPException(status_code=error.status_code, detail={
        "code": error.code, "message": error.message,
    })


class SourceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=2048)
    label: Optional[str] = Field(default=None, max_length=120)


class SourceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Optional[str] = Field(default=None, max_length=120)
    enabled: Optional[bool] = None


@source_feeds_router.get("")
async def get_sources(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    sources = await list_sources(session, Principal(id=user.id))
    return _private_json({"sources": sources, "max_sources": MAX_SOURCES_PER_OWNER})


@source_feeds_router.post("")
async def post_source(
    body: SourceCreate,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        source = await create_source(
            session, Principal(id=user.id), url=body.url, label=body.label)
    except ApplicationError as error:
        raise _http_error(error) from None
    return _private_json({"source": source}, status_code=201)


@source_feeds_router.patch("/{source_id}")
async def patch_source(
    source_id: UUID,
    body: SourceUpdate,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        source = await update_source(
            session, Principal(id=user.id), source_id,
            label=body.label, enabled=body.enabled)
    except ApplicationError as error:
        raise _http_error(error) from None
    return _private_json({"source": source})


@source_feeds_router.delete("/{source_id}")
async def remove_source(
    source_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        await delete_source(session, Principal(id=user.id), source_id)
    except ApplicationError as error:
        raise _http_error(error) from None
    return _private_json({"deleted": True})


@source_feeds_router.post("/{source_id}/check")
async def post_check_source(
    source_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        result = await check_source_now(session, Principal(id=user.id), source_id)
    except ApplicationError as error:
        raise _http_error(error) from None
    return _private_json(result)


@source_feeds_router.get("/{source_id}/digest")
async def get_source_digest(
    source_id: UUID,
    limit: int = Query(default=20, ge=1, le=DIGEST_MAX_ITEMS),
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        result = await source_digest(
            session, Principal(id=user.id), source_id, limit=limit)
    except ApplicationError as error:
        raise _http_error(error) from None
    return _private_json(result)


@source_feeds_router.get("/digest")
async def get_global_digest(
    limit: int = Query(default=DIGEST_MAX_ITEMS, ge=1, le=DIGEST_MAX_ITEMS),
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    result = await global_digest(session, Principal(id=user.id), limit=limit)
    return _private_json(result)


@source_feeds_router.post("/entries/{entry_id}/capture")
async def post_capture_entry(
    entry_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        result = await capture_entry(session, Principal(id=user.id), entry_id)
    except ApplicationError as error:
        raise _http_error(error) from None
    return _private_json(result, status_code=201)
