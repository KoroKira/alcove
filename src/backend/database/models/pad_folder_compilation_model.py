"""Folder compilation versions (#500): one append-only history per
``(owner_id, folder)`` pair.

Mirrors ``pad_cited_summaries`` (#489): a regeneration inserts the next
version, it never updates or deletes a previous one, so the history
stays intact and auditable (who/when). Scoped to exactly one folder of
one owner -- the same boundary ``folder_members`` (#63) and
``folder_export`` (#462) use -- never a workspace-wide aggregate.
ON DELETE CASCADE: erasing the owner's account erases their
compilations with it.
"""

from uuid import uuid4

from sqlalchemy import (
    Boolean,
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


class PadFolderCompilationStore(Base):
    __tablename__ = "pad_folder_compilations"
    __table_args__ = (
        UniqueConstraint(
            "owner_id", "folder", "version",
            name="uq_folder_compilations_owner_folder_version",
        ),
        Index("ix_folder_compilations_owner_folder", "owner_id", "folder"),
        {"schema": SCHEMA_NAME},
    )

    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    owner_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    folder = Column(String(80), nullable=False)
    version = Column(Integer, nullable=False)
    # {"title": str} per plan entry, in order; the user-validated plan.
    plan = Column(JSONB, nullable=False)
    # [{"title", "status": "ok"|"hole", "bullets": [{"citation": {...}}]}]
    # -- see services/folder_compile.py for the exact shape. Every
    # citation here is a verbatim substring of its pad's own content.
    sections = Column(JSONB, nullable=False)
    holes = Column(JSONB, nullable=False)
    contradictions = Column(JSONB, nullable=False)
    pads_considered = Column(Integer, nullable=False, default=0)
    pads_truncated = Column(Boolean, nullable=False, default=False)
    sections_truncated = Column(Boolean, nullable=False, default=False)
    generated_by = Column(PGUUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
