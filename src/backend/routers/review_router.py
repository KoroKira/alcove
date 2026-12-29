"""Persisted FSRS review queue API (issues #119/#120).

The queue used to live only in browser localStorage (`alcove-quiz-fsrs`)
— ephemeral and single-device. These endpoints are the server source of
truth:

- ``GET    /api/review/queue``            due-first card list
- ``POST   /api/review/cards``            bulk keep/discard save (deduped)
- ``POST   /api/review/cards/{id}/grade`` apply FSRS-5 + log activity
- ``DELETE /api/review/cards/{id}``
- ``GET    /api/review/stats``            dashboard due counts/streak/activity
- ``GET    /api/review/digest``           morning digest: due cards + dormant folders
- ``POST   /api/review/quiz-results``     quiz errors feed the queue (#120)

Day indexes follow the frontend unit (``floor(ts/86400000)``); clients
send their local ``today`` so due dates follow the user's timezone.
Demo/read-only mode rejects every mutation at the middleware boundary
(services/demo_mode.py), like the other write APIs.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, StrictBool, field_validator
from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from application.highlights import Highlights
from application.pads import PadQueryService
from database.database import get_session
from database.models.flashcard_model import (
    AI_ORIGINS,
    FORMATS,
    ORIGINS,
    FlashcardStore,
    ReviewEventStore,
    dedupe_key,
)
from database.models.pad_model import PadStore
from dependencies import UserSession, require_auth
from application.audit import record_audit
from application.principal import Principal
from routers.ai.generation import _extract_doc_content
from services import fsrs, quiz_generator, weekly_debrief

logger = logging.getLogger(__name__)

review_router = APIRouter(prefix="/api/review", tags=["review"])

_MAX_BULK = 200
_MAX_TEXT = 4000
_MAX_FORMAT_DATA_CHARS = 8000

# Quiz generation (#496): bounded regardless of library size -- a few
# sources at a time, never a whole-library scan.
_QUIZ_GEN_MAX_PAD_IDS = 10
_QUIZ_GEN_MAX_HIGHLIGHT_IDS = 30
_QUIZ_GEN_MAX_TAGS = 10
_QUIZ_GEN_MAX_TAG_PADS = 10
_QUIZ_GEN_MAX_EXCERPTS_PER_PAD = 6
_QUIZ_GEN_MIN_EXCERPT_CHARS = 20


class FsrsStateIn(BaseModel):
    """Migrated localStorage state attached when a card is first saved."""

    due_day: int
    stability: float = Field(ge=0)
    difficulty: float = Field(ge=0, le=10)
    reps: int = Field(ge=0)
    lapses: int = Field(ge=0)
    state: str = "new"
    last_review_day: int = 0


class AiProvenanceIn(BaseModel):
    """Generation facts as known by the client that ran the model
    (#255). All optional: absent means not recorded, never invented."""

    model: Optional[str] = Field(default=None, max_length=200)
    generated_at: Optional[datetime] = None
    generation_id: Optional[str] = Field(default=None, max_length=100)


class CardIn(BaseModel):
    question: str = Field(min_length=1, max_length=_MAX_TEXT)
    answer: str = Field(min_length=1, max_length=_MAX_TEXT)
    pad_id: Optional[UUID] = None
    pad_title: Optional[str] = Field(default=None, max_length=200)
    source_excerpt: Optional[str] = Field(default=None, max_length=_MAX_TEXT)
    source_timestamp_seconds: Optional[float] = Field(default=None, ge=0)
    origin: str = "manual"
    # Quiz format (#496): "open" (default) or one of qcm/cloze/matching,
    # whose structured payload (options/blank/pairs) travels in
    # format_data -- see services/quiz_generator.DraftQuestion.to_dict.
    format: str = "open"
    format_data: Optional[dict] = None
    ai_provenance: Optional[AiProvenanceIn] = None
    fsrs: Optional[FsrsStateIn] = None

    @field_validator("format_data")
    @classmethod
    def _bounded_format_data(cls, value: Optional[dict]) -> Optional[dict]:
        if value is None:
            return None
        if len(json.dumps(value)) > _MAX_FORMAT_DATA_CHARS:
            raise ValueError(f"format_data must serialize to at most {_MAX_FORMAT_DATA_CHARS} characters")
        return value


class CardsBulkIn(BaseModel):
    cards: List[CardIn] = Field(min_length=1, max_length=_MAX_BULK)
    today: Optional[int] = None


class GradeIn(BaseModel):
    expected_reps: Optional[int] = Field(default=None, ge=0)
    rating: int = Field(ge=1, le=4)
    today: Optional[int] = None


class QuizResultIn(BaseModel):
    question: str = Field(min_length=1, max_length=_MAX_TEXT)
    answer: str = Field(min_length=1, max_length=_MAX_TEXT)
    correct: bool
    source_excerpt: Optional[str] = Field(default=None, max_length=_MAX_TEXT)


class QuizResultsIn(BaseModel):
    results: List[QuizResultIn] = Field(min_length=1, max_length=_MAX_BULK)
    pad_id: Optional[UUID] = None
    pad_title: Optional[str] = Field(default=None, max_length=200)
    ai_provenance: Optional[AiProvenanceIn] = None
    today: Optional[int] = None


class ReviewMarkIn(BaseModel):
    reviewed: bool = True


def _day(today: Optional[int]) -> int:
    # Reject absurd client days (clock skew is fine, year 2100 is not).
    if today is not None and 0 < today < 100_000:
        return today
    return fsrs.today()


class _OwnedPadRef:
    """Metadata-only pad reference (id + title snapshot source)."""

    __slots__ = ("id", "display_name")

    def __init__(self, pad_id: UUID, display_name: Optional[str]):
        self.id = pad_id
        self.display_name = display_name


async def _owned_pads(
    session: AsyncSession, owner_id: UUID, pad_ids: List[Optional[UUID]]
) -> dict[UUID, _OwnedPadRef]:
    """Provenance only sticks to pads the user owns; anything else is
    dropped to a title snapshot rather than leaking another pad's id.

    One projection query for the whole bulk (id + display_name):
    the previous per-item ``select(PadStore)`` was an N+1 (up to
    _MAX_BULK queries) that also detoasted each pad's full ``data``
    content for two metadata fields. Trashed or foreign pads are
    simply absent from the mapping, exactly as before.
    """
    wanted = {pad_id for pad_id in pad_ids if pad_id is not None}
    if not wanted:
        return {}
    stmt = select(PadStore.id, PadStore.display_name).where(
        PadStore.id.in_(wanted),
        PadStore.owner_id == owner_id,
        PadStore.deleted_at.is_(None),
    )
    return {
        row.id: _OwnedPadRef(row.id, row.display_name)
        for row in (await session.execute(stmt)).all()
    }


async def _owned_pad(
    session: AsyncSession, owner_id: UUID, pad_id: Optional[UUID]
) -> Optional[_OwnedPadRef]:
    if pad_id is None:
        return None
    return (await _owned_pads(session, owner_id, [pad_id])).get(pad_id)


async def _bulk_refresh(session: AsyncSession, cards: List[FlashcardStore]) -> None:
    """Reload mutated cards in ONE query (populate_existing) instead of
    one ``session.refresh`` per card.

    Only needed after an UPDATE: ``updated_at`` (onupdate=func.now())
    expires on commit and reading it in async context would raise
    MissingGreenlet. Fresh INSERTs need no reload at all — the ORM
    INSERT ... RETURNING already carries id/created_at/updated_at
    (verified on PostgreSQL 16 and SQLite, audit 2026-12-23), and
    expire_on_commit=False keeps every other attribute loaded.
    """
    if not cards:
        return
    stmt = (
        select(FlashcardStore)
        .where(FlashcardStore.id.in_([card.id for card in cards]))
        .execution_options(populate_existing=True)
    )
    (await session.execute(stmt)).scalars().all()


async def _upsert_cards(
    session: AsyncSession,
    owner_id: UUID,
    items: List[CardIn],
    today: int,
) -> tuple[List[FlashcardStore], int]:
    """Insert new cards, return (all matching cards, created count).

    Existing cards keep their FSRS state untouched — re-extracting or
    regenerating from a pad must never reset a schedule.
    """
    owned = await _owned_pads(
        session, owner_id, [item.pad_id for item in items]
    )
    prepared: List[tuple[CardIn, Optional[_OwnedPadRef], str]] = []
    seen: set[str] = set()
    for item in items:
        pad = owned.get(item.pad_id) if item.pad_id is not None else None
        key = dedupe_key(item.question, pad.id if pad else None)
        if key in seen:  # duplicate inside the same payload
            continue
        seen.add(key)
        prepared.append((item, pad, key))

    existing_stmt = select(FlashcardStore).where(
        FlashcardStore.owner_id == owner_id,
        FlashcardStore.dedupe_key.in_([key for _, _, key in prepared]),
    )
    existing = {
        card.dedupe_key: card
        for card in (await session.execute(existing_stmt)).scalars().all()
    }

    cards: List[FlashcardStore] = []
    mutated_existing: List[FlashcardStore] = []
    created = 0
    for item, pad, key in prepared:
        card = existing.get(key)
        origin = item.origin if item.origin in ORIGINS else "manual"
        card_format = item.format if item.format in FORMATS else "open"
        prov = item.ai_provenance if origin in AI_ORIGINS else None
        if card is not None and prov is not None:
            # A regenerated card that already exists keeps its schedule
            # and review mark; only fill provenance gaps, never overwrite
            # facts recorded earlier.
            filled = False
            if card.ai_model is None:
                card.ai_model = prov.model
                filled = True
            if card.ai_generated_at is None:
                card.ai_generated_at = prov.generated_at
                filled = True
            if card.ai_generation_id is None:
                card.ai_generation_id = prov.generation_id
                filled = True
            if filled:
                mutated_existing.append(card)
        if card is None:
            state = item.fsrs
            card = FlashcardStore(
                owner_id=owner_id,
                pad_id=pad.id if pad else None,
                pad_title=(pad.display_name if pad else item.pad_title),
                question=item.question.strip(),
                answer=item.answer.strip(),
                source_excerpt=item.source_excerpt,
                source_timestamp_seconds=item.source_timestamp_seconds,
                origin=origin,
                format=card_format,
                format_data=item.format_data if card_format != "open" else None,
                ai_model=prov.model if prov else None,
                ai_generated_at=prov.generated_at if prov else None,
                ai_generation_id=prov.generation_id if prov else None,
                dedupe_key=key,
                due_day=state.due_day if state else today,
                stability=state.stability if state else 0.0,
                difficulty=state.difficulty if state else 0.0,
                reps=state.reps if state else 0,
                lapses=state.lapses if state else 0,
                state=state.state if state and state.state in fsrs.STATES else "new",
                last_review_day=state.last_review_day if state else 0,
            )
            session.add(card)
            created += 1
        cards.append(card)
    await session.commit()
    # No per-card refresh: new cards came back complete via INSERT
    # RETURNING, untouched existing cards stay loaded
    # (expire_on_commit=False). Only provenance-filled existing cards
    # were UPDATEd, which expires updated_at: reload those in bulk.
    await _bulk_refresh(session, mutated_existing)
    return cards, created


def _apply_grade(
    session: AsyncSession, card: FlashcardStore, rating: int, today: int
) -> None:
    new_state = fsrs.review(
        fsrs.FsrsState(
            due_day=card.due_day,
            stability=card.stability,
            difficulty=card.difficulty,
            reps=card.reps,
            lapses=card.lapses,
            state=card.state,
            last_review_day=card.last_review_day,
        ),
        rating,
        today,
    )
    card.due_day = new_state.due_day
    card.stability = new_state.stability
    card.difficulty = new_state.difficulty
    card.reps = new_state.reps
    card.lapses = new_state.lapses
    card.state = new_state.state
    card.last_review_day = new_state.last_review_day
    session.add(
        ReviewEventStore(
            owner_id=card.owner_id,
            card_id=card.id,
            day=today,
            rating=rating,
            correct=rating >= 2,
        )
    )


@review_router.get("/queue")
async def get_queue(
    counts_only: bool = False,
    due_only: bool = False,
    limit: int = Query(default=200, ge=1, le=500),
    today: Optional[int] = None,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    day = _day(today)
    cards = []
    if not counts_only:
        stmt = select(FlashcardStore).where(FlashcardStore.owner_id == user.id)
        if due_only:
            stmt = stmt.where(FlashcardStore.due_day <= day)
        stmt = stmt.order_by(FlashcardStore.due_day, FlashcardStore.created_at).limit(limit)
        cards = (await session.execute(stmt)).scalars().all()
    if not counts_only and not due_only and len(cards) < limit:
        # Only an unfiltered, untruncated page contains all cards for this owner.
        total = len(cards)
        due = sum(card.due_day <= day for card in cards)
    else:
        total, due = (
            await session.execute(
                select(
                    func.count(),
                    func.count().filter(FlashcardStore.due_day <= day),
                ).where(FlashcardStore.owner_id == user.id)
            )
        ).one()
    return {
        "cards": [card.to_dict() for card in cards],
        "total": total,
        "due": due,
        "today": day,
    }


@review_router.post("/cards")
async def save_cards(
    payload: CardsBulkIn,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Keep/discard save step: only kept cards are sent; dedupe makes
    re-saving the same extraction a no-op for existing cards."""
    cards, created = await _upsert_cards(
        session, user.id, payload.cards, _day(payload.today)
    )
    return {
        "cards": [card.to_dict() for card in cards],
        "created": created,
        "existing": len(cards) - created,
    }


@review_router.get("/oral")
async def oral_queue(
    today: Optional[int] = None,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Only saved, due cards with a single accessible citation (#507)."""
    stmt = (
        select(FlashcardStore)
        .join(PadStore, PadStore.id == FlashcardStore.pad_id)
        .where(
            FlashcardStore.owner_id == user.id,
            PadStore.owner_id == user.id,
            PadStore.deleted_at.is_(None),
            FlashcardStore.due_day <= _day(today),
            func.trim(FlashcardStore.source_excerpt) != "",
            FlashcardStore.format != "matching",
        )
        .order_by(FlashcardStore.due_day, FlashcardStore.created_at, FlashcardStore.id)
        .limit(20)
    )
    return {"cards": [card.to_dict() for card in (await session.scalars(stmt)).all()]}


@review_router.post("/cards/{card_id}/grade")
async def grade_card(
    card_id: UUID,
    payload: GradeIn,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(FlashcardStore).where(
        FlashcardStore.id == card_id,
        FlashcardStore.owner_id == user.id,
    )
    if payload.expected_reps is not None:
        stmt = stmt.with_for_update()
    card = (await session.execute(stmt)).scalars().first()
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found")
    if payload.expected_reps is not None and card.reps != payload.expected_reps:
        raise HTTPException(status_code=409, detail="Card already reviewed")
    _apply_grade(session, card, payload.rating, _day(payload.today))
    await session.commit()
    await session.refresh(card)
    return {"card": card.to_dict()}


@review_router.delete("/cards/{card_id}")
async def delete_card(
    card_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(FlashcardStore).where(
        FlashcardStore.id == card_id,
        FlashcardStore.owner_id == user.id,
    )
    card = (await session.execute(stmt)).scalars().first()
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found")
    await session.delete(card)
    await session.commit()
    return {"deleted": True}


@review_router.post("/cards/{card_id}/review-mark")
async def mark_card_reviewed(
    card_id: UUID,
    payload: ReviewMarkIn,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Traceable human review of an AI-generated card (#255).

    Server-stamped who/when from the authenticated session — the client
    only says reviewed or not. Unmarking clears the trace (the card is
    back to "not reviewed", it does not keep a stale reviewer).
    """
    stmt = select(FlashcardStore).where(
        FlashcardStore.id == card_id,
        FlashcardStore.owner_id == user.id,
    )
    card = (await session.execute(stmt)).scalars().first()
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found")
    if payload.reviewed:
        card.reviewed_by_id = user.id
        card.reviewed_by_name = (getattr(user, "name", "") or getattr(user, "username", "") or getattr(user, "email", "") or "")[:200] or None
        card.reviewed_at = datetime.now(timezone.utc)
    else:
        card.reviewed_by_id = None
        card.reviewed_by_name = None
        card.reviewed_at = None
    await session.commit()
    await session.refresh(card)
    return {"card": card.to_dict()}

@review_router.get("/stats")
async def get_stats(
    today: Optional[int] = None,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Dashboard aggregates, computed in SQL (audit 2026-12-23).

    The previous version loaded every due_day and every
    (day, correct) event row into Python: unbounded with review
    history. Response semantics are unchanged, including the quirks:
    answered/correct count ALL events (future-dated included),
    activity covers day-6..day, and the streak is the consecutive
    run ending today, or yesterday when today has no event yet.
    Four aggregate queries, at most 7 rows back.
    """
    day = _day(today)
    due = FlashcardStore.due_day
    card_row = (
        await session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(case((due <= day, 1), else_=0)), 0),
                func.coalesce(
                    func.sum(case(((due > day) & (due <= day + 7), 1), else_=0)), 0
                ),
                func.coalesce(
                    func.sum(
                        case(((due > day + 7) & (due <= day + 14), 1), else_=0)
                    ),
                    0,
                ),
            ).where(FlashcardStore.owner_id == user.id)
        )
    ).one()
    total, due_today, due_week, due_next = (int(value) for value in card_row)

    correct_sum = func.coalesce(
        func.sum(case((ReviewEventStore.correct.is_(True), 1), else_=0)), 0
    )
    answered, correct = (
        int(value)
        for value in (
            await session.execute(
                select(func.count(), correct_sum).where(
                    ReviewEventStore.owner_id == user.id
                )
            )
        ).one()
    )

    activity_rows = (
        await session.execute(
            select(ReviewEventStore.day, func.count(), correct_sum)
            .where(
                ReviewEventStore.owner_id == user.id,
                ReviewEventStore.day >= day - 6,
                ReviewEventStore.day <= day,
            )
            .group_by(ReviewEventStore.day)
        )
    ).all()
    by_day = {row[0]: (int(row[1]), int(row[2])) for row in activity_rows}
    activity = [
        {
            "day": d,
            "answered": by_day.get(d, (0, 0))[0],
            "correct": by_day.get(d, (0, 0))[1],
        }
        for d in range(day - 6, day + 1)
    ]

    # Streak via gaps-and-islands over distinct active days <= today:
    # day - row_number() is constant inside a consecutive run. The
    # island with the latest day is the current streak iff it ends
    # today or yesterday; older means the streak is broken (0).
    distinct_days = (
        select(ReviewEventStore.day.label("day"))
        .where(
            ReviewEventStore.owner_id == user.id,
            ReviewEventStore.day <= day,
        )
        .distinct()
        .subquery()
    )
    numbered = select(
        distinct_days.c.day.label("day"),
        (
            distinct_days.c.day
            - func.row_number().over(order_by=distinct_days.c.day)
        ).label("island"),
    ).subquery()
    islands = (
        select(
            func.count().label("length"),
            func.max(numbered.c.day).label("last_day"),
        )
        .group_by(numbered.c.island)
        .subquery()
    )
    latest = (
        await session.execute(
            select(islands.c.length, islands.c.last_day)
            .order_by(islands.c.last_day.desc())
            .limit(1)
        )
    ).first()
    streak = int(latest[0]) if latest is not None and latest[1] >= day - 1 else 0

    return {
        "total": total,
        "due": {"today": due_today, "this_week": due_week, "next_week": due_next},
        "answered": answered,
        "correct": correct,
        "streak": streak,
        "activity": activity,
        "today": day,
    }


@review_router.get("/digest")
async def get_digest(
    today: Optional[int] = None,
    card_limit: int = Query(default=5, ge=1, le=50),
    folder_limit: int = Query(default=3, ge=1, le=10),
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Morning digest (resurfacing): due cards + dormant folders.

    Read-only, no streak and no overdue shaming — see
    services.daily_digest. The MCP ``daily_digest`` tool returns the
    same payload for agent nudges.
    """
    from services.daily_digest import build_daily_digest

    return await build_daily_digest(
        session, user.id, _day(today),
        card_limit=card_limit, folder_limit=folder_limit,
    )


class QuizGenerateIn(BaseModel):
    """Sources to draw a multi-format quiz draft from (#496). At least
    one of the three must be given; empty/unmatched sources just yield
    no questions, never an error."""

    pad_ids: List[UUID] = Field(default_factory=list, max_length=_QUIZ_GEN_MAX_PAD_IDS)
    highlight_ids: List[UUID] = Field(default_factory=list, max_length=_QUIZ_GEN_MAX_HIGHLIGHT_IDS)
    tags: List[str] = Field(default_factory=list, max_length=_QUIZ_GEN_MAX_TAGS)
    formats: List[str] = Field(default_factory=lambda: list(quiz_generator.FORMATS))
    max_questions: int = Field(default=10, ge=1, le=quiz_generator.MAX_QUESTIONS)
    lang: Optional[str] = Field(default=None, max_length=5)


def _split_excerpts(content: str, limit: int) -> List[str]:
    """Paragraph-bounded excerpts, short fragments dropped, capped per
    pad so one huge document cannot dominate (or blow up the cost of)
    a generation call."""
    paragraphs = (p.strip() for p in re.split(r"\n\s*\n", content or ""))
    return [p for p in paragraphs if len(p) >= _QUIZ_GEN_MIN_EXCERPT_CHARS][:limit]


@review_router.post("/quiz/generate")
async def generate_quiz(
    payload: QuizGenerateIn,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Deterministic multi-format quiz draft from highlights/tags/pads
    (#496) -- no Ollama, no network, bounded sources and questions.

    Read-only: this never touches ``flashcards``/FSRS. The draft is
    held client-side until the user validates individual questions;
    only ``POST /cards`` (with the kept ones) creates review-queue
    entries. A rejected or never-submitted draft question leaves
    nothing behind here.

    Ownership/sharing is enforced per source: ``highlight_ids`` go
    through :class:`Highlights.get_many` (same read boundary as the
    highlights panel), ``tags``-matched pads use the same
    ``include_public=False`` personal boundary tag-control itself uses
    (#491 fix), and direct ``pad_ids`` require ownership, like the
    existing ``/api/ai/quiz/extract``. Anything unreadable is silently
    dropped from the batch, never reported as a distinguishable error.
    """
    items: List[quiz_generator.SourceItem] = []

    if payload.highlight_ids:
        for row in await Highlights(session).get_many(user, payload.highlight_ids):
            text = (row.get("quote") or row.get("comment") or "").strip()
            if text:
                items.append(quiz_generator.SourceItem(
                    text=text, pad_id=row["pad_id"], pad_title=row["title"],
                    highlight_id=row["id"],
                ))

    pad_rows: List[PadStore] = []
    seen_pad_ids: set = set()
    if payload.pad_ids:
        stmt = select(PadStore).where(
            PadStore.id.in_(payload.pad_ids[:_QUIZ_GEN_MAX_PAD_IDS]),
            PadStore.deleted_at.is_(None),
            PadStore.owner_id == user.id,
            PadStore.pad_type == "document",
        )
        pad_rows.extend((await session.execute(stmt)).scalars().all())
    tags = [t.strip() for t in payload.tags[:_QUIZ_GEN_MAX_TAGS] if t.strip()]
    if tags:
        stmt = select(PadStore).where(
            PadStore.deleted_at.is_(None),
            PadStore.pad_type == "document",
            PadQueryService.readable_filter(user.id, None, include_public=False),
            or_(*(PadStore.tags.any(tag) for tag in tags)),
        ).order_by(PadStore.updated_at.desc()).limit(_QUIZ_GEN_MAX_TAG_PADS)
        pad_rows.extend((await session.execute(stmt)).scalars().all())

    for row in pad_rows:
        if row.id in seen_pad_ids:
            continue
        seen_pad_ids.add(row.id)
        content = _extract_doc_content(row)
        for excerpt in _split_excerpts(content, _QUIZ_GEN_MAX_EXCERPTS_PER_PAD):
            items.append(quiz_generator.SourceItem(
                text=excerpt, pad_id=row.id, pad_title=row.display_name,
            ))

    items = items[: quiz_generator.MAX_SOURCE_ITEMS]
    drafts = quiz_generator.generate_questions(
        items, formats=payload.formats, max_questions=payload.max_questions, lang=payload.lang,
    )
    return {"questions": [d.to_dict() for d in drafts], "sources_used": len(items)}


@review_router.post("/quiz-results")
async def save_quiz_results(
    payload: QuizResultsIn,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Feed kept quiz questions into the FSRS queue (#120).

    The client sends only kept questions (errors pre-checked in the UI).
    A wrong answer is graded Again (1) so the card resurfaces tomorrow;
    a kept correct answer is graded Good (3). Grading an existing card
    advances its schedule like a normal review.
    """
    day = _day(payload.today)
    items = [
        CardIn(
            question=result.question,
            answer=result.answer,
            pad_id=payload.pad_id,
            pad_title=payload.pad_title,
            source_excerpt=result.source_excerpt,
            origin="quiz",
            ai_provenance=payload.ai_provenance,
        )
        for result in payload.results
    ]
    cards, created = await _upsert_cards(session, user.id, items, day)
    # _upsert_cards may drop in-payload duplicates; grade by question key.
    by_key = {card.dedupe_key: card for card in cards}
    pad = await _owned_pad(session, user.id, payload.pad_id)
    graded = 0
    for result in payload.results:
        card = by_key.get(dedupe_key(result.question, pad.id if pad else None))
        if card is None:
            continue
        _apply_grade(session, card, 3 if result.correct else 1, day)
        graded += 1
    await session.commit()
    # Grading UPDATEd the cards (updated_at expired): one bulk reload
    # instead of one refresh per card.
    await _bulk_refresh(session, cards)
    return {
        "cards": [card.to_dict() for card in cards],
        "created": created,
        "existing": len(cards) - created,
        "graded": graded,
    }


@review_router.get("/stale")
async def get_stale_queue(
    offset: int = Query(0, ge=0, le=2147483647),
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    from services.stale_knowledge import stale_queue

    return await stale_queue(session, user.id, offset=offset)


@review_router.post("/stale/{pad_id}/snooze")
async def snooze_review(
    pad_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    from application.audit import record_audit
    from application.principal import principal_from_session
    from services.stale_knowledge import candidates, SNOOZE_ACTION, SNOOZE_DAYS

    query = candidates(user.id, datetime.now(timezone.utc)).where(PadStore.id == pad_id)
    if (await session.execute(query)).first() is None:
        raise HTTPException(404, "Review item not found")
    await record_audit(session, principal_from_session(user), action=SNOOZE_ACTION,
                       resource_type="pad", resource_id=pad_id)
    await session.commit()
    return {"days": SNOOZE_DAYS}


@review_router.get("/weekly")
async def weekly(response: Response, user=Depends(require_auth), session=Depends(get_session)):
    """Private, on-demand excerpts. Disabled accounts never read pad bodies."""
    response.headers["Cache-Control"] = "private, no-store"
    return await weekly_debrief.build(session, user.id, datetime.now(timezone.utc))


class WeeklyPreference(BaseModel):
    enabled: StrictBool


@review_router.post("/weekly")
async def set_weekly(payload: WeeklyPreference, user=Depends(require_auth), session=Depends(get_session)):
    event = await record_audit(
        session, Principal(id=user.id), resource_type=weekly_debrief.RESOURCE,
        resource_id=user.id, action="enable" if payload.enabled else "disable",
    )
    event.created_at = datetime.now(timezone.utc)
    await session.commit()
    return {"enabled": payload.enabled}


class WeeklyDecision(BaseModel):
    id: UUID
    accept: StrictBool


@review_router.post("/weekly/decision")
async def decide_weekly(payload: WeeklyDecision, user=Depends(require_auth), session=Depends(get_session)):
    # Rebuild from current ownership and consent. Never trust a client-supplied excerpt.
    digest = await weekly_debrief.build(session, user.id, datetime.now(timezone.utc))
    card = next((c for c in digest.get("cards", []) if c["id"] == payload.id), None)
    if not card:
        raise HTTPException(404, "Suggestion unavailable")
    await record_audit(session, Principal(id=user.id), resource_type=weekly_debrief.RESOURCE,
                       resource_id=payload.id, action="accept" if payload.accept else "reject")
    if payload.accept:
        source = card["source"]
        await _upsert_cards(session, user.id, [CardIn(
            question=card["question"], answer=card["answer"], origin="extract",
            pad_id=source["pad"], source_excerpt=source["excerpt"],
        )], _day(None))
    else:
        await session.commit()
    return {"accepted": payload.accept}
