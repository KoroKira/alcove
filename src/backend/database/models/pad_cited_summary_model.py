"""Cited summary versions (#489): one append-only history per pad.

Separate from ``pads``/``pad_versions`` on purpose -- a summary is a
derived artifact, never the source of truth, and it must never be
confused with (or overwrite) the pad's own content or edit history.
Every row is immutable once written: a regeneration inserts the next
``version``, it never updates or deletes a previous one, so the
history stays intact and auditable (who/when/which model).
ON DELETE CASCADE: erasing a pad erases its summaries with it.
"""

from uuid import uuid4

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID

from .base_model import Base, SCHEMA_NAME


class PadCitedSummaryStore(Base):
    __tablename__ = "pad_cited_summaries"
    __table_args__ = (
        UniqueConstraint("pad_id", "version", name="uq_pad_cited_summaries_pad_version"),
        Index("ix_pad_cited_summaries_pad_id", "pad_id"),
        {"schema": SCHEMA_NAME},
    )

    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    pad_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.pads.id", ondelete="CASCADE"),
        nullable=False,
    )
    version = Column(Integer, nullable=False)
    model = Column(String(120), nullable=False)
    status = Column(String(20), nullable=False)
    # Each entry: {"text": str, "citations": [{"quote","prefix","suffix","start","end"}]}.
    # Only server-verified bullets ever land here (services/cited_summary.py).
    short = Column(JSONB, nullable=False)
    detailed = Column(JSONB, nullable=False)
    coverage_cited = Column(Integer, nullable=False, default=0)
    coverage_total = Column(Integer, nullable=False, default=0)
    rejected = Column(Integer, nullable=False, default=0)
    generated_by = Column(PGUUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
