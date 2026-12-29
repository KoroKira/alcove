"""Pending human approvals for agent writes (issue #260).

When a credential (MCP key or API token) has ``require_approval`` set,
its write calls do not execute: they land here as proposals carrying
the exact arguments to replay, a human-readable preview/diff snapshot,
and an expiry. A signed-in human approves or rejects from Settings;
approval replays the stored call once, rejection/expiry/cancellation
never applies anything. Default (flag off) is the historical behaviour:
writes execute immediately and no row is created.
"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    String,
    Text,
)
from sqlalchemy import JSON
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.types import DateTime

from .base_model import Base, BaseModel, SCHEMA_NAME

PROPOSAL_SOURCES = ("mcp", "api_token", "capture_agent")
PROPOSAL_STATUSES = (
    "pending",
    "approved",
    "rejected",
    "expired",
    "cancelled",
    "failed",
)


class AgentWriteProposalStore(Base, BaseModel):
    __tablename__ = "agent_write_proposals"
    __table_args__ = (
        CheckConstraint(
            "source IN (%s)" % ", ".join("'%s'" % s for s in PROPOSAL_SOURCES),
            name="ck_agent_proposals_source",
        ),
        CheckConstraint(
            "status IN (%s)" % ", ".join("'%s'" % s for s in PROPOSAL_STATUSES),
            name="ck_agent_proposals_status",
        ),
        Index("ix_agent_proposals_owner_status", "owner_id", "status"),
        Index("ix_agent_proposals_credential", "source", "credential_id"),
        Index("ix_agent_proposals_expires", "expires_at"),
        {"schema": SCHEMA_NAME},
    )

    # The human who owns the credential and decides. Proposals die with
    # the account (account erasure also lists this table explicitly).
    owner_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Credential that proposed. No FK: it points at mcp_api_keys or
    # api_tokens depending on ``source``; the name is snapshotted so the
    # queue stays readable after revocation/deletion.
    source = Column(String(16), nullable=False)
    credential_id = Column(PGUUID(as_uuid=True), nullable=True)
    credential_name = Column(String(254), nullable=False, default="")
    # MCP tool name (write_note, edit_pad, ...) or API operation
    # (create_pad, update_pad_content, capture, ...).
    operation = Column(String(64), nullable=False)
    # Exact arguments to replay on approval, plus the credential's
    # workspace binding / scopes snapshot so replay is confined exactly
    # like the original call would have been.
    arguments = Column(
        JSONB().with_variant(JSON, "sqlite"), nullable=False, default=dict
    )
    workspace_id = Column(PGUUID(as_uuid=True), nullable=True)
    scopes = Column(
        JSONB().with_variant(JSON, "sqlite"), nullable=False, default=list
    )
    # Human-readable snapshot: title, pad name, before/after snippets
    # (truncated, with a flag). Never used for replay.
    preview = Column(
        JSONB().with_variant(JSON, "sqlite"), nullable=False, default=dict
    )
    # Canonical-arguments hash: an identical pending proposal from the
    # same credential is returned instead of duplicated.
    dedupe_hash = Column(String(64), nullable=False, index=True)
    status = Column(String(16), nullable=False, default="pending")
    expires_at = Column(DateTime(timezone=True), nullable=False)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    decided_by_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Replay outcome summary (ids/urls only, never full content).
    result = Column(JSONB().with_variant(JSON, "sqlite"), nullable=True)
    error = Column(Text, nullable=True)

    def __repr__(self) -> str:
        return (
            f"<AgentWriteProposalStore(id='{self.id}', "
            f"operation='{self.operation}', status='{self.status}')>"
        )
