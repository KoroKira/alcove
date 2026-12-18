"""Durable replay protection for externally retried mutations (#264)."""

from sqlalchemy import Column, DateTime, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID

from .base_model import Base, BaseModel, SCHEMA_NAME


class IdempotencyRecordStore(Base, BaseModel):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint(
            "principal_id", "scope", "operation", "idempotency_key",
            name="uq_idempotency_principal_scope_operation_key",
        ),
        Index("ix_idempotency_principal_id", "principal_id"),
        Index("ix_idempotency_expires_at", "expires_at"),
        {"schema": SCHEMA_NAME},
    )

    principal_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Credential scope (#264): "mcp-key:<id>" / "api-token:<id>" for a
    # specific key, "mcp-user" / "session" when the credential has no
    # key row (OAuth, browser), "" for pre-#264 rows. The same key
    # string under two different API keys is two logical operations.
    scope = Column(String(120), nullable=False, default="", server_default=text("''"))
    operation = Column(String(100), nullable=False)
    idempotency_key = Column(String(200), nullable=False)
    request_hash = Column(String(64), nullable=False)
    response = Column(JSONB, nullable=True)
    resource_id = Column(PGUUID(as_uuid=True), nullable=True)
    # Bounded retention (#264): after this instant the key may be
    # reused and the row is purged opportunistically. NULL only on
    # rows written before the column existed (treated as
    # created_at + TTL by application.idempotency).
    expires_at = Column(DateTime(timezone=True), nullable=True)
