"""Cited summary endpoints (#489).

Ollama itself is never called here -- generation runs client-side,
same as every other AI action since Phase 3B (see
``services/cited_summary.py`` for why). This router only: (1) hands
the caller the pad's own content so the browser can build its prompt
without a second round trip, (2) takes the browser's draft and
verifies every claimed quote against the pad's *stored* content
before anything is persisted, (3) serves the append-only version
history. ``require_pad_access``/``require_pad_write`` give the same
404 (unknown pad) / 404 (not a member -- existence never leaks) / 403
(viewer trying to write) boundary as every other per-pad resource.
"""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database.database import get_session
from database.models.pad_cited_summary_model import PadCitedSummaryStore
from dependencies import Pad, UserSession, require_pad_access, require_pad_write
from services.cited_summary import (
    MAX_BULLET_TEXT_CHARS,
    MAX_BULLETS,
    MAX_QUOTE_CHARS,
    MAX_QUOTES_PER_BULLET,
    MIN_QUOTE_CHARS,
    compose_cited_summary,
)

router = APIRouter(prefix="/cited-summary", tags=["ai"])

MAX_HISTORY = 20
# Browser-side prompt budget (AI_MAX_CONTEXT_CHARS on the Ollama proxy
# is 120000 by default): bounded well under it so this one source
# never starves the rest of the chat context the caller may combine it with.
MAX_SOURCE_CHARS = 20_000


class CitedBulletDraft(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_BULLET_TEXT_CHARS)
    quotes: list[str] = Field(min_length=1, max_length=MAX_QUOTES_PER_BULLET)

    @field_validator("quotes")
    @classmethod
    def _bounded_quotes(cls, value: list[str]) -> list[str]:
        for quote in value:
            if not (MIN_QUOTE_CHARS <= len(quote) <= MAX_QUOTE_CHARS):
                raise ValueError(
                    f"each quote must be {MIN_QUOTE_CHARS}-{MAX_QUOTE_CHARS} characters"
                )
        return value


class CitedSummaryDraft(BaseModel):
    model: str = Field(min_length=1, max_length=120)
    bullets: list[CitedBulletDraft] = Field(min_length=1, max_length=MAX_BULLETS)


def _row_payload(row: PadCitedSummaryStore, full: bool) -> dict:
    payload = {
        "version": row.version,
        "model": row.model,
        "status": row.status,
        "coverage": {"cited": row.coverage_cited, "total": row.coverage_total},
        "rejected": row.rejected,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
    if full:
        payload["short"] = row.short
        payload["detailed"] = row.detailed
    return payload


def _document_content(pad: Pad) -> str:
    if pad.pad_type != "document":
        raise HTTPException(
            400, "Cited summary is only available for document pads"
        )
    data = pad.data if isinstance(pad.data, dict) else {}
    return data.get("content") or ""


@router.get("/{pad_id}/source")
async def get_cited_summary_source(
    pad_access: tuple[Pad, UserSession] = Depends(require_pad_access),
):
    """The pad's own content, bounded, for the browser to build its prompt
    from -- avoids a second GET /api/pad/{id} just for this."""
    pad, _user = pad_access
    content = _document_content(pad)
    return {"content": content[:MAX_SOURCE_CHARS], "title": pad.display_name, "id": str(pad.id), "truncated": len(content) > MAX_SOURCE_CHARS}


@router.get("/{pad_id}")
async def get_cited_summary(
    pad_access: tuple[Pad, UserSession] = Depends(require_pad_access),
    session: AsyncSession = Depends(get_session),
):
    pad, _user = pad_access
    rows = (
        await session.execute(
            select(PadCitedSummaryStore)
            .where(PadCitedSummaryStore.pad_id == pad.id)
            .order_by(PadCitedSummaryStore.version.desc())
            .limit(MAX_HISTORY)
        )
    ).scalars().all()
    if not rows:
        return {"latest": None, "history": []}
    return {
        "latest": _row_payload(rows[0], full=True),
        "history": [_row_payload(r, full=False) for r in rows],
    }


@router.get("/{pad_id}/versions/{version}")
async def get_cited_summary_version(
    version: int,
    pad_access: tuple[Pad, UserSession] = Depends(require_pad_access),
    session: AsyncSession = Depends(get_session),
):
    pad, _user = pad_access
    row = (
        await session.execute(
            select(PadCitedSummaryStore).where(
                PadCitedSummaryStore.pad_id == pad.id,
                PadCitedSummaryStore.version == version,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Summary version not found")
    return _row_payload(row, full=True)


@router.post("/{pad_id}")
async def generate_cited_summary(
    body: CitedSummaryDraft,
    pad_access: tuple[Pad, UserSession] = Depends(require_pad_write),
    session: AsyncSession = Depends(get_session),
):
    """Verify the browser's draft against the pad's stored content and
    persist the next version. Never trusts the draft's own quote
    offsets -- only the text, re-located here (services.cited_summary)."""
    pad, user = pad_access
    content = _document_content(pad)
    result = compose_cited_summary(content, body.model, body.bullets)

    next_version = (
        await session.execute(
            select(PadCitedSummaryStore.version)
            .where(PadCitedSummaryStore.pad_id == pad.id)
            .order_by(PadCitedSummaryStore.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    next_version = (next_version or 0) + 1

    row = PadCitedSummaryStore(
        pad_id=pad.id,
        version=next_version,
        model=result["model"],
        status=result["status"],
        short=result["short"],
        detailed=result["detailed"],
        coverage_cited=result["coverage"]["cited"],
        coverage_total=result["coverage"]["total"],
        rejected=result["rejected"],
        generated_by=user.id,
    )
    session.add(row)
    try:
        await session.commit()
    except IntegrityError:
        # Two concurrent generations on the same pad raced for the same
        # version number: ask the caller to retry rather than silently
        # dropping one of them.
        await session.rollback()
        raise HTTPException(
            409, "Another summary was generated concurrently; retry"
        ) from None
    return _row_payload(row, full=True)
