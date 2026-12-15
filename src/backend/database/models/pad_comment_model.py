"""Pad comments: one-level threads with mentions and resolution (#73).

Guest comments (#63) come through a commenter share link without an
account: ``author_id`` is NULL, ``guest_name`` carries the display name
the guest typed, and ``share_link_id`` records which link let them in
(SET NULL on link deletion, so history survives revocation cleanup).
Exactly one of ``author_id`` / ``guest_name`` is set — enforced by the
``ck_pad_comments_author_xor_guest`` check.

A thread is a root comment (``parent_id IS NULL``) plus its replies;
replies to replies are flattened onto the root by the application
service, so the tree never grows deeper than one level. Roots may carry
an optional anchor naming the block or element they discuss
(``anchor_id``/``anchor_label``), or a text selection inside a document
pad (``anchor_quote`` plus the ``anchor_prefix``/``anchor_suffix``
context and the ``anchor_start``/``anchor_end`` character offsets in
the pad source at creation time). The quote is a snapshot so the
thread stays readable after the anchored text moves or disappears;
clients re-locate it by offsets, then context, then nearest quote
match, and report it as orphaned when nothing matches.

Deletion is soft (``deleted_at``): the body is cleared by the service
and the row stays so replies keep their context. ``mentioned_user_ids``
stores the validated recipient ids (JSON list of UUID strings) so edits
can diff old vs new mentions and only notify the newly added ones.
"""

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, Integer, String, Text
from sqlalchemy import JSON
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.types import DateTime

from .base_model import Base, BaseModel, SCHEMA_NAME


class PadCommentStore(Base, BaseModel):
    __tablename__ = "pad_comments"
    __table_args__ = (
        CheckConstraint(
            "parent_id IS NULL OR anchor_id IS NULL",
            name="ck_pad_comments_anchor_root_only",
        ),
        Index("ix_pad_comments_pad_created", "pad_id", "created_at"),
        Index("ix_pad_comments_pad_parent", "pad_id", "parent_id"),
        Index("ix_pad_comments_author", "author_id"),
        Index("ix_pad_comments_share_link", "share_link_id"),
        CheckConstraint(
            "(author_id IS NOT NULL AND guest_name IS NULL)"
            " OR (author_id IS NULL AND guest_name IS NOT NULL)",
            name="ck_pad_comments_author_xor_guest",
        ),
        {"schema": SCHEMA_NAME},
    )

    pad_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.pads.id", ondelete="CASCADE"),
        nullable=False,
    )
    parent_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.pad_comments.id", ondelete="CASCADE"),
        nullable=True,
    )
    # NULL for guest comments (see module docstring); the XOR check
    # constraint keeps member and guest authorship mutually exclusive.
    author_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=True,
    )
    guest_name = Column(String(80), nullable=True)
    share_link_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.share_links.id", ondelete="SET NULL"),
        nullable=True,
    )
    body = Column(Text, nullable=False)
    anchor_id = Column(String(200), nullable=True)
    anchor_label = Column(String(200), nullable=True)
    # Text-selection anchor (#73): exact selected text, surrounding
    # context and source offsets. All NULL for pad-level threads.
    anchor_quote = Column(Text, nullable=True)
    anchor_prefix = Column(String(120), nullable=True)
    anchor_suffix = Column(String(120), nullable=True)
    anchor_start = Column(Integer, nullable=True)
    anchor_end = Column(Integer, nullable=True)
    mentioned_user_ids = Column(
        JSONB().with_variant(JSON, "sqlite"), nullable=False, default=list
    )
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    resolved_by = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="SET NULL"),
        nullable=True,
    )
    edited_at = Column(DateTime(timezone=True), nullable=True)
    deleted_at = Column(DateTime(timezone=True), nullable=True)


__all__ = ["PadCommentStore"]
