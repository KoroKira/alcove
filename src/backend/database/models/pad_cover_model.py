"""Cached dashboard covers derived from a pad's source PDF.

One row per pad, filled lazily by ``services.pad_cover`` when a card
whose first image is a dead relative ``../media/page<N>.jpg`` ref is
viewed (see that module for the discovery). The JPEG lives here, not
in ``pads.thumbnail_url``, so the pad list projection never ships
thousands of data URIs; ``source_hash`` binds the render to the exact
(source_url, image ref) pair so editing either invalidates it.
ON DELETE CASCADE: erasing a pad erases its cover with it.
"""

from sqlalchemy import Column, DateTime, ForeignKey, LargeBinary, String, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID

from .base_model import Base, SCHEMA_NAME


class PadCoverStore(Base):
    __tablename__ = "pad_covers"
    __table_args__ = {"schema": SCHEMA_NAME}

    pad_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.pads.id", ondelete="CASCADE"),
        primary_key=True,
    )
    source_hash = Column(String(64), nullable=False)
    jpeg = Column(LargeBinary, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
