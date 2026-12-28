"""Searchable text extracted from a pad's PDF/DOCX attachments (#466).

One row per bounded chunk of one embedded attachment, always tied to
its parent pad: the pad's read boundary is the only authority that
decides who may see a chunk (services.attachment_search joins pads
and applies the same readable filter as pad search). There is no
owner column on purpose -- duplicating it would let the copy drift
from the pad's sharing state and leak after a transfer/revoke.

Only the *current* pad content is indexed: replacing a pad's index
deletes its previous chunks, so removing an attachment (or restoring
an older version without it) removes its text from search. Version
history is never indexed. ON DELETE CASCADE: purging a pad purges
its chunks with it; a trashed pad keeps its rows (like embeddings)
but search excludes trashed pads, so restore needs no re-extraction.
"""

from sqlalchemy import (
    Column, DateTime, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID

from .base_model import Base, SCHEMA_NAME


class PadAttachmentChunkStore(Base):
    __tablename__ = "pad_attachment_chunks"
    __table_args__ = (
        UniqueConstraint(
            "pad_id", "attachment_key", "chunk_index",
            name="uq_pad_attachment_chunks_pad_key_index",
        ),
        Index("ix_pad_attachment_chunks_pad_id", "pad_id"),
        # Accent-folded substring search: pg_trgm GIN on the folded
        # text, same pattern as pads.search_text. Declared here so a
        # fresh create_all bootstrap gets it; migration
        # f466c0ffee022 builds it on existing databases.
        Index(
            "ix_pad_attachment_chunks_folded_trgm",
            "text_folded",
            postgresql_using="gin",
            postgresql_ops={"text_folded": "gin_trgm_ops"},
        ),
        {"schema": SCHEMA_NAME},
    )

    id = Column(PGUUID(as_uuid=True), primary_key=True)
    pad_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.pads.id", ondelete="CASCADE"),
        nullable=False,
    )
    # SHA-256 of the attachment bytes: identical bytes embedded twice
    # in one pad are one indexed attachment, and re-indexing the same
    # content reproduces the same keys (idempotent backfill).
    attachment_key = Column(String(64), nullable=False)
    attachment_name = Column(String(255), nullable=False)
    mime = Column(String(100), nullable=False)
    # Citation anchor: PDF page (1-based) or DOCX heading section.
    # Exactly one is set for extracted chunks; both may be NULL only
    # for text before the first DOCX heading.
    page = Column(Integer, nullable=True)
    section = Column(String(500), nullable=True)
    chunk_index = Column(Integer, nullable=False, default=0)
    text = Column(Text, nullable=False)
    # lower(unaccent(text)) computed in Python at index time so the
    # search predicate is a plain LIKE on both PostgreSQL and SQLite
    # harnesses (no unaccent extension dependency at read time).
    text_folded = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
