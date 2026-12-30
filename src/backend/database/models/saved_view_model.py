"""Pinned saved views (#541): named, owner-scoped library filter presets.

A saved view stores only an allowlisted filter combination -- exactly
the query parameters ``GET /api/pad/index`` already accepts (folder,
pad_type, tag(s), status, verification, title_query, sort, workspace
scope), validated and cleaned in ``application.saved_views`` before
the row is ever written. It never stores a pad id, a query result or
anything content-shaped: reopening a view re-runs the normal, bounded,
paginated library query with those filters, so it can never return
more than the owner's current access already allows, and a filter
combination that later matches nothing just pages empty.

Strictly owner-scoped: no sharing surface at all here, so no other
user can ever reach a row, read or write. ON DELETE CASCADE on the
user: erasing the account erases every saved view with it (no
explicit tracking in application.account_erasure, same convention as
source_feeds, #506).

Bounded by construction (enforced in application.saved_views): at
most SAVED_VIEW_MAX_PER_OWNER views per owner, name at most
SAVED_VIEW_NAME_MAX characters. ``pinned`` toggles whether a view
shows in the quick-access strip without deleting it; ``position`` is
the bounded, append-only creation order used to sort that strip --
gaps left by a delete are harmless, ordering only.
"""
from sqlalchemy import (
    JSON, Boolean, CheckConstraint, Column, ForeignKey, Index, Integer, String,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID

from .base_model import Base, BaseModel, SCHEMA_NAME

SAVED_VIEW_NAME_MAX = 80
SAVED_VIEW_MAX_PER_OWNER = 30


class SavedViewStore(Base, BaseModel):
    __tablename__ = "saved_views"
    __table_args__ = (
        CheckConstraint("position >= 0", name="ck_saved_views_position_bounded"),
        # Listing (owner, pinned-first, creation order): one indexed
        # scan, never a sort over every view the instance holds.
        Index("ix_saved_views_owner_pinned", "owner_id", "pinned", "position"),
        {"schema": SCHEMA_NAME},
    )

    owner_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    name = Column(String(SAVED_VIEW_NAME_MAX), nullable=False)
    # JSONB on Postgres; plain JSON variant keeps SQLite unit tests working
    # (same convention as webhook_model.events, notification_model.payload).
    filters = Column(JSONB().with_variant(JSON(), "sqlite"), nullable=False, default=dict)
    pinned = Column(Boolean, nullable=False, default=True)
    position = Column(Integer, nullable=False, default=0)
