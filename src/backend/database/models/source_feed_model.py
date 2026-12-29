"""Followed sources (#506): opt-in RSS/Atom feeds, deduplicated digest.

A source is a user-chosen feed URL -- no platform scraping, no external
account, no paid service. Checking it is bounded end to end; see
``services.source_feeds`` for the hard caps (sources per owner, check
frequency, entries examined per check, fetch size/timeout, digest
size). Nothing a check finds is ever turned into a pad automatically:
a new, non-duplicate entry sits in ``source_entries`` until the owner
captures it explicitly (the same ``application.capture`` flow as any
other link, one click in the digest); a duplicate is flagged with its
reason and never written anywhere else.
"""
from sqlalchemy import (
    Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer,
    String, Text, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID

from .base_model import Base, BaseModel, SCHEMA_NAME


class SourceFeedStore(Base, BaseModel):
    __tablename__ = "source_feeds"
    __table_args__ = (
        Index("ix_source_feeds_owner_id", "owner_id"),
        # Periodic poller (services.source_feeds.run_source_check_poller):
        # one bounded batch of due, enabled sources, never a scan of every
        # source row.
        Index("ix_source_feeds_due", "enabled", "next_check_at"),
        {"schema": SCHEMA_NAME},
    )

    owner_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    url = Column(Text, nullable=False)
    label = Column(String(120), nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    # Set after every check (success or failure) to now + the minimum
    # check interval: a disabled source is never fetched, and a failing
    # one is never retried more often than a healthy one.
    next_check_at = Column(DateTime(timezone=True), nullable=True)
    last_checked_at = Column(DateTime(timezone=True), nullable=True)
    last_manual_check_at = Column(DateTime(timezone=True), nullable=True)
    last_check_ok = Column(Boolean, nullable=True)
    # Short, operator-facing reason only (timeout, blocked, HTTP 404...);
    # never the raw exception/traceback -- see services.source_feeds.
    last_check_error = Column(String(200), nullable=True)
    last_new_count = Column(Integer, nullable=False, default=0)
    last_duplicate_count = Column(Integer, nullable=False, default=0)


class SourceEntryStore(Base, BaseModel):
    """One feed item kept for dedupe + digest (#506).

    Only ``new`` and ``duplicate`` entries are ever written here --
    an entry already seen on a previous check of the same source (same
    ``guid``) is simply skipped, never re-inserted, never re-counted.
    ``captured_pad_id`` is a plain, unenforced pointer (no FK, same
    convention as ``pads.inbox_proposal_id``) set only once the owner
    explicitly captures the entry; it never feeds back into dedupe.
    """

    __tablename__ = "source_entries"
    __table_args__ = (
        UniqueConstraint("source_id", "guid", name="uq_source_entries_source_guid"),
        CheckConstraint(
            "status IN ('new', 'duplicate', 'captured')",
            name="ck_source_entries_status",
        ),
        # Bounded digest reads (global and per-source): indexed, newest
        # first, never a scan over every entry the owner's sources hold.
        Index("ix_source_entries_owner_created", "owner_id", "created_at"),
        Index("ix_source_entries_source_created", "source_id", "created_at"),
        {"schema": SCHEMA_NAME},
    )

    source_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.source_feeds.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Denormalized from source_feeds.owner_id: the global digest and the
    # owner-only visibility check both filter this column directly, never
    # through a join to source_feeds for every row.
    owner_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    guid = Column(String(600), nullable=False)
    canonical_url = Column(Text, nullable=True)
    title = Column(String(300), nullable=False)
    summary = Column(String(600), nullable=True)
    published_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(String(16), nullable=False, default="new")
    duplicate_reason = Column(String(40), nullable=True)
    duplicate_pad_id = Column(PGUUID(as_uuid=True), nullable=True)
    captured_at = Column(DateTime(timezone=True), nullable=True)
    captured_pad_id = Column(PGUUID(as_uuid=True), nullable=True)
