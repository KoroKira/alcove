"""Persisted FSRS review queue (issues #119/#120).

One row per flashcard, owner-scoped, with pad provenance and the full
FSRS-5 state inline (no separate review_state table: the state is 1:1
with the card and always read/written together). ``review_events`` is
the append-only activity log behind the Review dashboard
(streak/accuracy), replacing the old localStorage log.

Dedupe: ``dedupe_key`` = sha256(normalized question + pad scope), unique
per owner, so regenerating cards from the same pad never duplicates the
queue. The pad title is snapshotted so provenance survives pad deletion
(``pad_id`` goes NULL via ON DELETE SET NULL).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Optional

from sqlalchemy import (
    Boolean,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import UUID as SQLUUID

from .base_model import Base, BaseModel, SCHEMA_NAME

ORIGINS = ("extract", "generated", "quiz", "manual", "import")


def normalize_question(question: str) -> str:
    """Case/accent/punctuation-insensitive form used for dedupe."""
    folded = unicodedata.normalize("NFKD", question)
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    folded = re.sub(r"[^\w\s]", " ", folded.lower(), flags=re.UNICODE)
    return re.sub(r"\s+", " ", folded).strip()


def dedupe_key(question: str, pad_id: Optional[object]) -> str:
    scope = str(pad_id) if pad_id else ""
    return hashlib.sha256(f"{scope}\n{normalize_question(question)}".encode()).hexdigest()


class FlashcardStore(Base, BaseModel):
    __tablename__ = "flashcards"
    __table_args__ = (
        UniqueConstraint("owner_id", "dedupe_key", name="uq_flashcards_owner_dedupe"),
        Index("ix_flashcards_owner_due", "owner_id", "due_day"),
        Index("ix_flashcards_pad_id", "pad_id"),
        {"schema": SCHEMA_NAME},
    )

    owner_id = Column(
        SQLUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Provenance: source pad when known (NULL for topic-generated cards
    # and after the pad is hard-deleted); title snapshot keeps the
    # "where did this come from" answer readable either way.
    pad_id = Column(
        SQLUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.pads.id", ondelete="SET NULL"),
        nullable=True,
    )
    pad_title = Column(String(200), nullable=True)
    question = Column(Text, nullable=False)
    answer = Column(Text, nullable=False)
    source_excerpt = Column(Text, nullable=True)
    # Seconds into the source media when the card came from a
    # timestamped transcript; NULL otherwise.
    source_timestamp_seconds = Column(Float, nullable=True)
    origin = Column(String(20), nullable=False, default="manual")
    dedupe_key = Column(String(64), nullable=False)

    # FSRS-5 state (services/fsrs.py, day-index unit).
    due_day = Column(Integer, nullable=False)
    stability = Column(Float, nullable=False, default=0.0)
    difficulty = Column(Float, nullable=False, default=0.0)
    reps = Column(Integer, nullable=False, default=0)
    lapses = Column(Integer, nullable=False, default=0)
    state = Column(String(20), nullable=False, default="new")
    last_review_day = Column(Integer, nullable=False, default=0)

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "pad_id": str(self.pad_id) if self.pad_id else None,
            "pad_title": self.pad_title,
            "question": self.question,
            "answer": self.answer,
            "source_excerpt": self.source_excerpt,
            "source_timestamp_seconds": self.source_timestamp_seconds,
            "origin": self.origin,
            "due_day": self.due_day,
            "stability": self.stability,
            "difficulty": self.difficulty,
            "reps": self.reps,
            "lapses": self.lapses,
            "state": self.state,
            "last_review_day": self.last_review_day,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class ReviewEventStore(Base, BaseModel):
    """One graded review (flashcard session or quiz-fed card)."""

    __tablename__ = "review_events"
    __table_args__ = (
        Index("ix_review_events_owner_day", "owner_id", "day"),
        {"schema": SCHEMA_NAME},
    )

    owner_id = Column(
        SQLUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    card_id = Column(
        SQLUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.flashcards.id", ondelete="CASCADE"),
        nullable=True,
    )
    day = Column(Integer, nullable=False)
    rating = Column(Integer, nullable=False)
    correct = Column(Boolean, nullable=False)
