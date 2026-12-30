"""Pinned saved views (#541): browser-session-only CRUD.

Mounted at ``/api/saved-views``. Same boundary as followed sources
(#506) and the capture inbox: ``require_auth``, no API-token path --
pinning a dashboard filter combination is the owner's own gesture on
their own library, never something an agent credential needs to reach
directly.
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from application.errors import ApplicationError
from application.principal import Principal
from application.saved_views import (
    create_view,
    delete_view,
    list_views,
    update_view,
)
from database.database import get_session
from database.models.saved_view_model import SAVED_VIEW_MAX_PER_OWNER, SAVED_VIEW_NAME_MAX
from dependencies import UserSession, require_auth

saved_views_router = APIRouter(prefix="/api/saved-views", tags=["SavedViews"])


def _private_json(body: dict, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        jsonable_encoder(body), status_code=status_code,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


def _http_error(error: ApplicationError) -> HTTPException:
    return HTTPException(status_code=error.status_code, detail={
        "code": error.code, "message": error.message,
    })


class SavedViewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=SAVED_VIEW_NAME_MAX)
    filters: dict = Field(default_factory=dict)
    pinned: bool = True


class SavedViewUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[str] = Field(default=None, min_length=1, max_length=SAVED_VIEW_NAME_MAX)
    filters: Optional[dict] = None
    pinned: Optional[bool] = None


@saved_views_router.get("")
async def get_saved_views(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    views = await list_views(session, Principal(id=user.id))
    return _private_json({"views": views, "max_views": SAVED_VIEW_MAX_PER_OWNER})


@saved_views_router.post("")
async def post_saved_view(
    body: SavedViewCreate,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        view = await create_view(
            session, Principal(id=user.id),
            name=body.name, filters=body.filters, pinned=body.pinned,
        )
    except ApplicationError as error:
        raise _http_error(error) from None
    return _private_json({"view": view}, status_code=201)


@saved_views_router.patch("/{view_id}")
async def patch_saved_view(
    view_id: UUID,
    body: SavedViewUpdate,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        view = await update_view(
            session, Principal(id=user.id), view_id,
            name=body.name, filters=body.filters, pinned=body.pinned,
        )
    except ApplicationError as error:
        raise _http_error(error) from None
    return _private_json({"view": view})


@saved_views_router.delete("/{view_id}")
async def remove_saved_view(
    view_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        await delete_view(session, Principal(id=user.id), view_id)
    except ApplicationError as error:
        raise _http_error(error) from None
    return _private_json({"deleted": True})
