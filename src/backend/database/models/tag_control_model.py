"""User-scoped tag control (#491): favorites, auto-tag rules, merge reports.

Three independent, additive tables, all owned by a single user (never
shared, never workspace-wide):

- ``tag_favorites``: tags a user pinned to the top of their own tag
  list. One row per (user, tag).
- ``tag_rules``: explicit "if tag X / folder Y / source Z then add
  tag W" rules a user configured themselves. Matched only at pad
  creation (``application.pad_writes.create_pad``) -- never replayed
  over the existing library, so there is no silent background
  auto-tag pass.
- ``tag_merge_operations``: one row per source->target tag
  merge/rename a user applied across their library, carrying a
  bounded per-pad report (previous and new tags) so the operation can
  later be undone as long as the pad's tags have not diverged since.
"""

from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID

from .base_model import Base, SCHEMA_NAME

TAG_MAX_LENGTH = 50
MAX_FAVORITES_PER_USER = 50
MAX_RULES_PER_USER = 100
MAX_REPORT_ITEMS = 200


class TagFavoriteStore(Base):
    __tablename__ = "tag_favorites"
    __table_args__ = ({"schema": SCHEMA_NAME},)

    user_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    tag = Column(String(TAG_MAX_LENGTH), primary_key=True)
    position = Column(Integer, nullable=False, default=0, server_default="0")
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class TagRuleStore(Base):
    """One explicit "if X then add tag Z" rule, owned by one user."""

    __tablename__ = "tag_rules"
    __table_args__ = (
        CheckConstraint(
            "match_type IN ('tag', 'folder', 'source_type')",
            name="ck_tag_rules_match_type",
        ),
        {"schema": SCHEMA_NAME},
    )

    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    owner_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    match_type = Column(String(20), nullable=False)
    match_value = Column(String(80), nullable=False)
    add_tag = Column(String(TAG_MAX_LENGTH), nullable=False)
    enabled = Column(Boolean, nullable=False, default=True, server_default="true")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "match_type": self.match_type,
            "match_value": self.match_value,
            "add_tag": self.add_tag,
            "enabled": bool(self.enabled),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class TagMergeOperationStore(Base):
    """A source->target tag merge/rename applied across the owner's pads.

    ``items`` is a bounded (:data:`MAX_REPORT_ITEMS`) JSON list of
    ``{pad_id, display_name, previous_tags, new_tags, status,
    undo_status}``, enough to drive an honest undo: a pad is restored
    only if its tags still equal ``new_tags`` exactly (never
    diverged); otherwise the item is reported as an undo conflict,
    never silently overwritten.
    """

    __tablename__ = "tag_merge_operations"
    __table_args__ = ({"schema": SCHEMA_NAME},)

    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    owner_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_tag = Column(String(TAG_MAX_LENGTH), nullable=False)
    target_tag = Column(String(TAG_MAX_LENGTH), nullable=False)
    reason = Column(Text, nullable=True)
    applied_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    undone_at = Column(DateTime(timezone=True), nullable=True)
    total_matched = Column(Integer, nullable=False, default=0)
    processed_count = Column(Integer, nullable=False, default=0)
    applied_count = Column(Integer, nullable=False, default=0)
    capped = Column(Boolean, nullable=False, default=False, server_default="false")
    items = Column(JSONB, nullable=False, default=list)

    def to_dict(self, *, include_items: bool = True) -> dict:
        d = {
            "id": str(self.id),
            "source_tag": self.source_tag,
            "target_tag": self.target_tag,
            "reason": self.reason,
            "applied_at": self.applied_at.isoformat() if self.applied_at else None,
            "undone_at": self.undone_at.isoformat() if self.undone_at else None,
            "total_matched": int(self.total_matched),
            "processed_count": int(self.processed_count),
            "applied_count": int(self.applied_count),
            "capped": bool(self.capped),
            "items_truncated": len(self.items or []) < int(self.processed_count),
        }
        if include_items:
            d["items"] = list(self.items or [])
        return d
