"""Per-pad card banner: a custom image or a chosen generated motif.

One row per pad, written only when the owner/editor picks something
other than the default (``mode`` is never 'auto': a reset deletes the
row instead, so absence of a row *is* auto — same shape as
``pad_covers``). ``image``/``image_mime``/``image_hash`` are filled
only for mode='custom' (the processed re-encode, see
services/pad_banner.py, never the original upload bytes); ``motif``/
``palette``/``seed_salt`` only matter for mode='generated'.
ON DELETE CASCADE: erasing a pad erases its banner choice with it.
"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID

from .base_model import Base, SCHEMA_NAME


class PadBannerStore(Base):
    __tablename__ = "pad_banners"
    __table_args__ = (
        CheckConstraint(
            "mode IN ('generated', 'custom')", name="ck_pad_banners_mode"
        ),
        {"schema": SCHEMA_NAME},
    )

    pad_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.pads.id", ondelete="CASCADE"),
        primary_key=True,
    )
    mode = Column(String(20), nullable=False)
    motif = Column(String(40), nullable=True)
    palette = Column(String(40), nullable=True)
    seed_salt = Column(Integer, nullable=False, default=0, server_default="0")
    image = Column(LargeBinary, nullable=True)
    image_mime = Column(String(40), nullable=True)
    image_hash = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    updated_by = Column(PGUUID(as_uuid=True), nullable=True)
