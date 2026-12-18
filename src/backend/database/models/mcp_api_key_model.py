from sqlalchemy import ARRAY, Boolean, CheckConstraint, Column, String, DateTime, ForeignKey, Index, text
from sqlalchemy import UUID as SQLUUID

from .base_model import Base, BaseModel, SCHEMA_NAME
from .delegation_columns import DelegationColumns
from .key_budget_columns import KeyBudgetColumns


class McpApiKey(Base, BaseModel, KeyBudgetColumns, DelegationColumns):
    """Machine-to-machine API key for the MCP endpoint.

    Separate from user web sessions (Keycloak/OIDC) — this is how non-browser
    clients (hub-bot, agents) authenticate `tools/call`. Lifecycle (create /
    verify / revoke / rotate) lives in services.mcp_api_key_service, which is
    the only code allowed to touch secret_hash.

    Never stores the raw secret, only its digest. `public_id` is a cleartext
    lookup prefix so verification is an indexed point query instead of a
    scan over every row's hash.
    """
    __tablename__ = "mcp_api_keys"
    __table_args__ = (
        Index("ix_mcp_api_keys_owner_id", "owner_id"),
        Index("ix_mcp_api_keys_workspace_id", "workspace_id"),
        Index("ix_mcp_api_keys_delegated_from_id", "delegated_from_id"),
        # #275: mandate depth is bounded (see agent_delegation).
        CheckConstraint("delegation_depth >= 0 AND delegation_depth <= 3",
                        name="ck_mcp_api_keys_delegation_depth"),
        CheckConstraint("cardinality(scopes) > 0 AND scopes <@ ARRAY['read', 'write']::varchar[]",
                        name="ck_mcp_api_keys_scopes"),
        # #262: NULL ceiling = unlimited; a set ceiling is positive.
        CheckConstraint(
            "(daily_call_limit IS NULL OR daily_call_limit > 0) AND "
            "(daily_write_limit IS NULL OR daily_write_limit > 0) AND "
            "(daily_pad_limit IS NULL OR daily_pad_limit > 0)",
            name="ck_mcp_api_keys_daily_limits"),
        {"schema": SCHEMA_NAME},
    )

    owner_id = Column(
        SQLUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    public_id = Column(String(32), nullable=False, unique=True, index=True)
    secret_hash = Column(String(64), nullable=False)
    name = Column(String(254), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    last_used_at = Column(DateTime(timezone=True), nullable=True)
    scopes = Column(ARRAY(String(16)), nullable=False, default=lambda: ["read"],
                    server_default=text("ARRAY['read']::varchar[]"))
    # #62 strict: optional single-workspace binding. NULL = legacy
    # unbound key (all readable pads, unchanged behaviour); set = the
    # key only ever sees/creates pads whose home is this workspace.
    # SET NULL is only a DB safety net: verification re-checks
    # membership, and workspace deletion revokes bound keys first, so
    # a bound key can never silently widen to unbound.
    workspace_id = Column(
        SQLUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.workspaces.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )
    # #260: opt-in human approval. False (default) = write tools run
    # immediately, the historical behaviour. True = every write tool
    # call becomes a pending proposal a human approves in Settings.
    require_approval = Column(
        Boolean, nullable=False, default=False, server_default=text("false"))

    def __repr__(self) -> str:
        return f"<McpApiKey(id='{self.id}', owner_id='{self.owner_id}', public_id='{self.public_id}')>"
