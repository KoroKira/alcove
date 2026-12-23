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

import logging
from datetime import datetime, timezone
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.database import get_session
from database.models.flashcard_model import (
    AI_ORIGINS,
    ORIGINS,
    FlashcardStore,
    ReviewEventStore,
    dedupe_key,
)
from database.models.pad_model import PadStore
from dependencies import UserSession, require_auth
from services import fsrs

logger = logging.getLogger(__name__)

review_router = APIRouter(prefix="/api/review", tags=["review"])

_MAX_BULK = 200
_MAX_TEXT = 4000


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
    ai_provenance: Optional[AiProvenanceIn] = None
    fsrs: Optional[FsrsStateIn] = None


class CardsBulkIn(BaseModel):
    cards: List[CardIn] = Field(min_length=1, max_length=_MAX_BULK)
    today: Optional[int] = None


class GradeIn(BaseModel):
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
    created = 0
    for item, pad, key in prepared:
        card = existing.get(key)
        origin = item.origin if item.origin in ORIGINS else "manual"
        prov = item.ai_provenance if origin in AI_ORIGINS else None
        if card is not None and prov is not None:
            # A regenerated card that already exists keeps its schedule
            # and review mark; only fill provenance gaps, never overwrite
            # facts recorded earlier.
            if card.ai_model is None:
                card.ai_model = prov.model
            if card.ai_generated_at is None:
                card.ai_generated_at = prov.generated_at
            if card.ai_generation_id is None:
                card.ai_generation_id = prov.generation_id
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
    for card in cards:
        await session.refresh(card)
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
    due_only: bool = False,
    limit: int = Query(default=200, ge=1, le=500),
    today: Optional[int] = None,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    day = _day(today)
    stmt = select(FlashcardStore).where(FlashcardStore.owner_id == user.id)
    if due_only:
        stmt = stmt.where(FlashcardStore.due_day <= day)
    stmt = stmt.order_by(FlashcardStore.due_day, FlashcardStore.created_at).limit(limit)
    cards = (await session.execute(stmt)).scalars().all()
    total = (
        await session.execute(
            select(func.count())
            .select_from(FlashcardStore)
            .where(FlashcardStore.owner_id == user.id)
        )
    ).scalar_one()
    due = (
        await session.execute(
            select(func.count())
            .select_from(FlashcardStore)
            .where(
                FlashcardStore.owner_id == user.id,
                FlashcardStore.due_day <= day,
            )
        )
    ).scalar_one()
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
    card = (await session.execute(stmt)).scalars().first()
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found")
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
    day = _day(today)
    due_rows = (
        await session.execute(
            select(FlashcardStore.due_day).where(
                FlashcardStore.owner_id == user.id
            )
        )
    ).scalars().all()
    due_today = sum(1 for d in due_rows if d <= day)
    due_week = sum(1 for d in due_rows if day < d <= day + 7)
    due_next = sum(1 for d in due_rows if day + 7 < d <= day + 14)

    events = (
        await session.execute(
            select(ReviewEventStore.day, ReviewEventStore.correct).where(
                ReviewEventStore.owner_id == user.id
            )
        )
    ).all()
    answered = len(events)
    correct = sum(1 for _, ok in events if ok)

    activity = []
    for offset in range(6, -1, -1):
        d = day - offset
        day_events = [ok for event_day, ok in events if event_day == d]
        activity.append(
            {"day": d, "answered": len(day_events), "correct": sum(day_events)}
        )

    active_days = {event_day for event_day, _ in events}
    streak = 0
    cursor = day if day in active_days else day - 1
    while cursor in active_days:
        streak += 1
        cursor -= 1

    return {
        "total": len(due_rows),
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
    for card in cards:
        await session.refresh(card)
    return {
        "cards": [card.to_dict() for card in cards],
        "created": created,
        "existing": len(cards) - created,
        "graded": graded,
    }
