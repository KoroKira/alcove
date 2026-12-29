"""Governance anchor for the capture-inbox suggestion agent (#501).

One row per owner, created lazily on first capture. Reuses the exact
same budget mechanics as an MCP key (``KeyBudgetColumns`` /
``services.key_budgets.charge``) instead of a second budget system:
one "call" is charged per capture the agent generates a suggestion
for. ``revoked_at`` is the owner's stop gesture -- set it and the
agent proposes nothing further; existing pending proposals from this
credential are cancelled the same way an MCP key's are
(``application.agent_approvals.cancel_for_credential``).

The agent itself never writes a pad: every folder/tag change it
proposes lands as a ``capture_agent``-sourced row in the existing
``agent_write_proposals`` queue (#260) and only applies when the
owner approves it there (or in the inbox, which calls the same
approve/reject code).
"""

from sqlalchemy import Column, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import UUID as PGUUID

from .base_model import Base, BaseModel, SCHEMA_NAME
from .key_budget_columns import KeyBudgetColumns


class CaptureAgentStore(Base, BaseModel, KeyBudgetColumns):
    __tablename__ = "capture_agents"
    __table_args__ = ({"schema": SCHEMA_NAME},)

    owner_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    revoked_at = Column(DateTime(timezone=True), nullable=True, default=None)

    def __repr__(self) -> str:
        return f"<CaptureAgentStore(id='{self.id}', owner_id='{self.owner_id}')>"
