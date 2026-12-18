"""Persistent API credentials; raw secrets are never stored."""

from sqlalchemy import Boolean, CheckConstraint, Column, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.types import DateTime

from .base_model import Base, BaseModel, SCHEMA_NAME
from .delegation_columns import DelegationColumns
from .key_budget_columns import KeyBudgetColumns


class ApiTokenStore(Base, BaseModel, KeyBudgetColumns, DelegationColumns):
    __tablename__ = "api_tokens"
    __table_args__ = (
        Index("ix_api_tokens_user_id", "user_id"),
        Index("ix_api_tokens_token_hash", "token_hash"),
        Index("ix_api_tokens_workspace_id", "workspace_id"),
        Index("ix_api_tokens_delegated_from_id", "delegated_from_id"),
        # #275: mandate depth is bounded (see agent_delegation).
        CheckConstraint("delegation_depth >= 0 AND delegation_depth <= 3",
                        name="ck_api_tokens_delegation_depth"),
        # #262: NULL ceiling = unlimited; a set ceiling is positive.
        CheckConstraint(
            "(daily_call_limit IS NULL OR daily_call_limit > 0) AND "
            "(daily_write_limit IS NULL OR daily_write_limit > 0) AND "
            "(daily_pad_limit IS NULL OR daily_pad_limit > 0)",
            name="ck_api_tokens_daily_limits"),
        {"schema": SCHEMA_NAME},
    )

    user_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    name = Column(String(120), nullable=False)
    token_prefix = Column(String(32), nullable=False, unique=True)
    token_hash = Column(String(64), nullable=False, unique=True)
    scopes = Column(JSONB, nullable=False, default=list)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    last_used_at = Column(DateTime(timezone=True), nullable=True)
    # #62 strict: optional single-workspace binding, same contract as
    # McpApiKey.workspace_id (NULL = legacy unbound).
    workspace_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.workspaces.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )
    # #260: opt-in human approval for pad writes, same contract as
    # McpApiKey.require_approval. False = immediate writes (default).
    require_approval = Column(
        Boolean, nullable=False, default=False, server_default=text("false"))
