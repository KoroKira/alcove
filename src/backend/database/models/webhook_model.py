"""Outbound webhooks for agents (issue #60).

The signing secret must be recoverable to compute HMAC signatures, so it
is stored as-is (like every webhook provider that signs with a shared
secret); it is generated server-side, shown exactly once at creation /
rotation, and never serialised by list endpoints. Treat database access
as secret access — see docs/WEBHOOKS.md.
"""
from sqlalchemy import JSON, Boolean, Column, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID

from .base_model import Base, BaseModel, SCHEMA_NAME


class WebhookStore(Base, BaseModel):
    __tablename__ = "webhooks"
    __table_args__ = (
        Index("ix_webhooks_owner_id", "owner_id"),
        {"schema": SCHEMA_NAME},
    )

    owner_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    name = Column(String(120), nullable=False)
    url = Column(Text, nullable=False)
    secret = Column(String(128), nullable=False)
    # Subset of services.webhooks.PAD_EVENTS, e.g. ["pad.created"].
    # JSONB on Postgres; plain JSON variant keeps SQLite unit tests working.
    events = Column(JSONB().with_variant(JSON(), "sqlite"), nullable=False, default=list)
    active = Column(Boolean, nullable=False, default=True)
    # Consecutive terminally-failed deliveries; auto-disable at the cap in
    # services.webhooks so a dead endpoint stops costing retries.
    consecutive_failures = Column(Integer, nullable=False, default=0)
    last_delivery_at = Column(DateTime(timezone=True), nullable=True)
    last_status = Column(Integer, nullable=True)


class WebhookDeliveryStore(Base, BaseModel):
    """One delivery = one event fanned out to one webhook, with retries.

    ``pad_id`` is deliberately not a foreign key: the log must survive the
    pad being deleted (that deletion is itself an event worth logging).
    """

    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        Index("ix_webhook_deliveries_webhook_created", "webhook_id", "created_at"),
        Index("ix_webhook_deliveries_due", "status", "next_attempt_at"),
        {"schema": SCHEMA_NAME},
    )

    webhook_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.webhooks.id", ondelete="CASCADE"),
        nullable=False,
    )
    event = Column(String(40), nullable=False)
    pad_id = Column(PGUUID(as_uuid=True), nullable=True)
    payload = Column(JSONB().with_variant(JSON(), "sqlite"), nullable=False)
    # pending -> success | failed (terminal). Retries keep status=pending
    # with next_attempt_at pushed out by the backoff schedule.
    status = Column(String(20), nullable=False, default="pending")
    attempts = Column(Integer, nullable=False, default=0)
    response_status = Column(Integer, nullable=True)
    error = Column(Text, nullable=True)
    next_attempt_at = Column(DateTime(timezone=True), nullable=True)
    delivered_at = Column(DateTime(timezone=True), nullable=True)
