"""One directed dependency or canonical unordered link. Empty card = pad."""
from uuid import uuid4

from sqlalchemy import UUID, CheckConstraint, Column, ForeignKey, Index, String, UniqueConstraint

from .base_model import Base, SCHEMA_NAME


class PadRelation(Base):
    __tablename__ = "pad_relations"
    id = Column(UUID, primary_key=True, default=uuid4)
    source = Column(UUID, ForeignKey(f"{SCHEMA_NAME}.pads.id", ondelete="CASCADE"), nullable=False)
    source_card = Column(String(128), nullable=False)
    target = Column(UUID, ForeignKey(f"{SCHEMA_NAME}.pads.id", ondelete="CASCADE"), nullable=False)
    target_card = Column(String(128), nullable=False)
    kind = Column(String(10), nullable=False)
    __table_args__ = (
        UniqueConstraint("source", "source_card", "target", "target_card", "kind"),
        Index("ix_relations_target", "target", "target_card"),
        CheckConstraint("kind IN ('blocked_by', 'related')"),
        CheckConstraint("source <> target OR source_card <> target_card"),
    )

    @property
    def ends(self):
        return (self.source, self.source_card), (self.target, self.target_card)
