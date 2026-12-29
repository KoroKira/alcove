"""Folder compiler (#500): session-authenticated, same boundary as the
rest of the pad API (``application.folder_compile``). ``folder`` is a
query param, not a path segment -- folder names are free text up to 80
characters and may contain characters that do not round-trip cleanly
through a URL path segment.
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from application import folder_compile
from application.errors import ApplicationError
from application.principal import Principal
from application.workspaces import resolve_workspace_scope
from database.database import get_session
from dependencies import UserSession, require_auth
from services.folder_compile import MAX_SECTION_TITLE_CHARS, MAX_SECTIONS

folder_compile_router = APIRouter(prefix="/api/folder-compile", tags=["folder-compile"])


def _http_error(error: Exception) -> Exception:
    if isinstance(error, ApplicationError):
        from fastapi import HTTPException

        return HTTPException(status_code=error.status_code, detail=error.message)
    raise error


async def _scope(session: AsyncSession, user_id: UUID, workspace_id: Optional[UUID]):
    try:
        return await resolve_workspace_scope(session, user_id, workspace_id)
    except ApplicationError as error:
        raise _http_error(error) from error


class CompileRequest(BaseModel):
    plan: list[str] = Field(min_length=1, max_length=MAX_SECTIONS)
    owner_id: Optional[UUID] = None
    workspace_id: Optional[UUID] = None

    @field_validator("plan")
    @classmethod
    def _bounded_titles(cls, value: list[str]) -> list[str]:
        for title in value:
            if len(title) > MAX_SECTION_TITLE_CHARS:
                raise ValueError(f"each plan section title must be at most {MAX_SECTION_TITLE_CHARS} characters")
        return value


@folder_compile_router.post("")
async def compile_folder_endpoint(
    body: CompileRequest,
    folder: str,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    scope = await _scope(session, user.id, body.workspace_id)
    owner_id = body.owner_id or user.id
    try:
        return await folder_compile.compile_folder(
            session, Principal(id=user.id), owner_id=owner_id, folder=folder,
            plan=body.plan, workspace_id=scope,
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@folder_compile_router.get("")
async def get_folder_compilation_endpoint(
    folder: str,
    owner_id: Optional[UUID] = None,
    workspace_id: Optional[UUID] = None,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    scope = await _scope(session, user.id, workspace_id)
    try:
        return await folder_compile.get_compilation(
            session, Principal(id=user.id), owner_id=owner_id or user.id,
            folder=folder, workspace_id=scope,
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@folder_compile_router.get("/versions/{version}")
async def get_folder_compilation_version_endpoint(
    version: int,
    folder: str,
    owner_id: Optional[UUID] = None,
    workspace_id: Optional[UUID] = None,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    scope = await _scope(session, user.id, workspace_id)
    try:
        return await folder_compile.get_compilation_version(
            session, Principal(id=user.id), owner_id=owner_id or user.id,
            folder=folder, version=version, workspace_id=scope,
        )
    except ApplicationError as error:
        raise _http_error(error) from error
