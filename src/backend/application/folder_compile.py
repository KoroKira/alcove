"""Folder compiler (#500): sourced briefing over one existing folder.

Access boundary reuses ``PadQueryService.readable_filter`` with
``include_public=False`` (the #491 fix: a personal/derived artifact
must never pull in a stranger's public pad just because it happens to
share a folder name) combined with an explicit ``owner_id`` match, so
the pads considered are exactly: the folder owner's own pads, plus any
pad in that folder the caller can read via a direct grant or a
``folder_members`` grant (#63) -- the same roles ``folder_export``
(#462) and the rest of the pad API already enforce. A folder that
exists but holds nothing the caller may read is indistinguishable from
one that does not exist (404 either way): no existence leak.

Compilation itself is deterministic and extractive
(``services/folder_compile.py``): no LLM, client or server side.
History is append-only per ``(owner_id, folder)``, exactly like
``pad_cited_summaries`` (#489).
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from application.audit import record_audit
from application.errors import ResourceNotFoundError, ValidationError
from application.pads import PadQueryService
from application.principal import Principal
from database.models.pad_folder_compilation_model import PadFolderCompilationStore
from database.models.pad_model import PadStore
from services.folder_compile import MAX_SECTIONS, compile_sections

MAX_FOLDER_LENGTH = 80
MAX_HISTORY = 20


def _validate_folder(folder: str) -> str:
    folder = (folder or "").strip()
    if not folder or len(folder) > MAX_FOLDER_LENGTH:
        raise ValidationError("Folder name must be 1-80 characters")
    return folder


def _validate_plan(plan: list[str]) -> list[str]:
    cleaned = [p.strip() for p in (plan or []) if p and p.strip()]
    if not cleaned:
        raise ValidationError("Plan must have at least one section")
    if len(cleaned) > MAX_SECTIONS:
        raise ValidationError(f"At most {MAX_SECTIONS} plan sections")
    return cleaned


def _base_filters(owner_id: UUID, folder: str, workspace_id: Optional[UUID]) -> list:
    filters = [PadStore.owner_id == owner_id, PadStore.folder == folder,
               PadStore.deleted_at.is_(None)]
    if workspace_id is not None:
        filters.append(PadStore.workspace_id == workspace_id)
    return filters


async def _assert_folder_readable(
    session: AsyncSession, principal: Principal, *, owner_id: UUID, folder: str,
    workspace_id: Optional[UUID],
) -> None:
    """Cheap existence-only gate for the read-only endpoints (history,
    one version): same boundary as ``_load_document_pads`` below,
    without pulling pad content. Raises ``ResourceNotFoundError`` if
    the folder has no pad at all for this owner (regardless of
    readability) or none this caller may read -- the same "not found"
    a stranger and an empty folder both get, no existence leak.
    """
    base_filters = _base_filters(owner_id, folder, workspace_id)
    known = await session.scalar(select(PadStore.id).where(*base_filters).limit(1))
    if known is None:
        raise ResourceNotFoundError("Folder not found")
    readable = PadQueryService.readable_filter(principal.id, workspace_id, include_public=False)
    visible = await session.scalar(
        select(PadStore.id).where(*base_filters, readable).limit(1)
    )
    if visible is None:
        raise ResourceNotFoundError("Folder not found")


async def _load_document_pads(
    session: AsyncSession, principal: Principal, *, owner_id: UUID, folder: str,
    workspace_id: Optional[UUID],
) -> tuple[list[dict], bool]:
    """The bounded set of document pads this caller may read in this
    folder, plus whether the folder holds more than the cap. Raises
    ``ResourceNotFoundError`` exactly like ``_assert_folder_readable``.
    """
    from services.folder_compile import MAX_PADS

    base_filters = _base_filters(owner_id, folder, workspace_id)
    known = await session.scalar(select(PadStore.id).where(*base_filters).limit(1))
    if known is None:
        raise ResourceNotFoundError("Folder not found")

    readable = PadQueryService.readable_filter(principal.id, workspace_id, include_public=False)
    rows = (await session.execute(
        select(PadStore.id, PadStore.display_name, PadStore.data)
        .where(*base_filters, readable, PadStore.pad_type == "document")
        .order_by(PadStore.updated_at.desc(), PadStore.id)
        .limit(MAX_PADS + 1)
    )).all()
    truncated = len(rows) > MAX_PADS
    rows = rows[:MAX_PADS]
    if not rows:
        raise ResourceNotFoundError("Folder not found")
    pads = [
        {
            "id": str(row.id),
            "title": row.display_name or "",
            "content": (row.data or {}).get("content") or "",
        }
        for row in rows
    ]
    return pads, truncated


def _row_payload(row: PadFolderCompilationStore, *, full: bool) -> dict:
    payload = {
        "version": row.version,
        "folder": row.folder,
        "owner_id": str(row.owner_id),
        "pads_considered": row.pads_considered,
        "pads_truncated": row.pads_truncated,
        "sections_truncated": row.sections_truncated,
        "holes": row.holes,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
    if full:
        payload["plan"] = row.plan
        payload["sections"] = row.sections
        payload["contradictions"] = row.contradictions
    return payload


async def compile_folder(
    session: AsyncSession, principal: Principal, *, owner_id: UUID, folder: str,
    plan: list[str], workspace_id: Optional[UUID] = None,
) -> dict:
    folder = _validate_folder(folder)
    plan = _validate_plan(plan)
    pads, pads_truncated = await _load_document_pads(
        session, principal, owner_id=owner_id, folder=folder, workspace_id=workspace_id,
    )
    result = compile_sections(pads, plan)
    # compile_sections re-bounds the pad list itself; pads_truncated is
    # "the folder held more than the cap", already known from the query.
    result["pads_truncated"] = result["pads_truncated"] or pads_truncated

    next_version = await session.scalar(
        select(PadFolderCompilationStore.version)
        .where(PadFolderCompilationStore.owner_id == owner_id,
               PadFolderCompilationStore.folder == folder)
        .order_by(PadFolderCompilationStore.version.desc())
        .limit(1)
    )
    next_version = (next_version or 0) + 1

    row = PadFolderCompilationStore(
        owner_id=owner_id,
        folder=folder,
        version=next_version,
        plan=result["plan"],
        sections=result["sections"],
        holes=result["holes"],
        contradictions=result["contradictions"],
        pads_considered=result["pads_considered"],
        pads_truncated=result["pads_truncated"],
        sections_truncated=result["sections_truncated"],
        generated_by=principal.id,
    )
    session.add(row)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise ValidationError("Another compilation was generated concurrently; retry") from None
    await record_audit(
        session, principal, action="folder.compiled", resource_type="folder",
        metadata={
            "owner_id": str(owner_id), "folder": folder, "version": next_version,
            "pads_considered": result["pads_considered"],
            "holes": len(result["holes"]), "contradictions": len(result["contradictions"]),
        },
    )
    await session.commit()
    return _row_payload(row, full=True)


async def get_compilation(
    session: AsyncSession, principal: Principal, *, owner_id: UUID, folder: str,
    workspace_id: Optional[UUID] = None,
) -> dict:
    folder = _validate_folder(folder)
    # Reuse the same readable/exists boundary as compile_folder: no
    # history for a folder this caller cannot (or no longer) read.
    await _assert_folder_readable(
        session, principal, owner_id=owner_id, folder=folder, workspace_id=workspace_id,
    )
    rows = (await session.execute(
        select(PadFolderCompilationStore)
        .where(PadFolderCompilationStore.owner_id == owner_id,
               PadFolderCompilationStore.folder == folder)
        .order_by(PadFolderCompilationStore.version.desc())
        .limit(MAX_HISTORY)
    )).scalars().all()
    if not rows:
        return {"latest": None, "history": []}
    return {
        "latest": _row_payload(rows[0], full=True),
        "history": [_row_payload(r, full=False) for r in rows],
    }


async def get_compilation_version(
    session: AsyncSession, principal: Principal, *, owner_id: UUID, folder: str,
    version: int, workspace_id: Optional[UUID] = None,
) -> dict:
    folder = _validate_folder(folder)
    await _assert_folder_readable(
        session, principal, owner_id=owner_id, folder=folder, workspace_id=workspace_id,
    )
    row = (await session.execute(
        select(PadFolderCompilationStore).where(
            PadFolderCompilationStore.owner_id == owner_id,
            PadFolderCompilationStore.folder == folder,
            PadFolderCompilationStore.version == version,
        )
    )).scalar_one_or_none()
    if row is None:
        raise ResourceNotFoundError("Compilation version not found")
    return _row_payload(row, full=True)
