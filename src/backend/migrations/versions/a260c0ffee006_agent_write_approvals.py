"""human approvals for agent writes (#260)

Revision ID: a260c0ffee006
Revises: a261c0ffee006

Additive and reversible:
- ``mcp_api_keys`` and ``api_tokens`` gain ``require_approval``
  (boolean, default false). False is every existing credential, so
  the upgrade changes no behaviour until an owner opts a key/token
  into proposal mode in Settings;
- new ``agent_write_proposals`` table: pending write proposals with
  exact replay arguments, preview snapshot, expiry and decision
  trace;
- widens the notification type checks with ``agent_approval``.

Idempotent like the budget/marking lots: CI bootstraps ORM metadata
before stamping, so columns/table/constraints may already exist. The
downgrade drops the proposals table and the flag columns; the widened
notification check stays (narrowing it would require deleting
agent_approval notifications, and a wider check is harmless).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "a260c0ffee006"
down_revision: Union[str, None] = "a261c0ffee006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"

_NOTIFICATION_TYPES = (
    "pad_shared", "pad_share_removed", "agent_write",
    "invitation_request", "invitation_accepted", "key_budget",
    "agent_approval", "mention", "comment",
)

_PROPOSAL_STATUSES = (
    "pending", "approved", "rejected", "expired", "cancelled", "failed",
)


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def _columns(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=SCHEMA)}


def _checks(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_check_constraints(table, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    for table in ("mcp_api_keys", "api_tokens"):
        if table in tables and "require_approval" not in _columns(bind, table):
            op.add_column(
                table,
                sa.Column("require_approval", sa.Boolean(), nullable=False,
                          server_default=sa.text("false")),
                schema=SCHEMA,
            )

    if "agent_write_proposals" not in tables:
        op.create_table(
            "agent_write_proposals",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True),
                      server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True),
                      server_default=sa.func.now()),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True),
                      sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
                      nullable=False),
            sa.Column("source", sa.String(16), nullable=False),
            sa.Column("credential_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("credential_name", sa.String(254), nullable=False,
                      server_default=""),
            sa.Column("operation", sa.String(64), nullable=False),
            sa.Column("arguments", postgresql.JSONB(), nullable=False,
                      server_default=sa.text("'{}'::jsonb")),
            sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("scopes", postgresql.JSONB(), nullable=False,
                      server_default=sa.text("'[]'::jsonb")),
            sa.Column("preview", postgresql.JSONB(), nullable=False,
                      server_default=sa.text("'{}'::jsonb")),
            sa.Column("dedupe_hash", sa.String(64), nullable=False),
            sa.Column("status", sa.String(16), nullable=False,
                      server_default="pending"),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("decided_by_id", postgresql.UUID(as_uuid=True),
                      sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="SET NULL"),
                      nullable=True),
            sa.Column("result", postgresql.JSONB(), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
            sa.CheckConstraint("source IN ('mcp', 'api_token')",
                               name="ck_agent_proposals_source"),
            sa.CheckConstraint(
                "status IN (%s)" % ", ".join("'%s'" % s for s in _PROPOSAL_STATUSES),
                name="ck_agent_proposals_status"),
            schema=SCHEMA,
        )
        op.create_index("ix_agent_proposals_owner_status",
                        "agent_write_proposals", ["owner_id", "status"],
                        schema=SCHEMA)
        op.create_index("ix_agent_proposals_credential",
                        "agent_write_proposals", ["source", "credential_id"],
                        schema=SCHEMA)
        op.create_index("ix_agent_proposals_expires",
                        "agent_write_proposals", ["expires_at"], schema=SCHEMA)
        op.create_index("ix_agent_write_proposals_dedupe_hash",
                        "agent_write_proposals", ["dedupe_hash"], schema=SCHEMA)

    types_sql = ", ".join("'%s'" % t for t in _NOTIFICATION_TYPES)
    for table, constraint in (
        ("notifications", "ck_notifications_type"),
        ("notification_preferences", "ck_notification_prefs_type"),
    ):
        if table not in tables:
            continue
        if constraint in _checks(bind, table):
            op.drop_constraint(constraint, table, schema=SCHEMA, type_="check")
        op.create_check_constraint(
            constraint, table, f"type IN ({types_sql})", schema=SCHEMA
        )


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    if "agent_write_proposals" in tables:
        op.drop_table("agent_write_proposals", schema=SCHEMA)
    for table in ("mcp_api_keys", "api_tokens"):
        if table in tables and "require_approval" in _columns(bind, table):
            op.drop_column(table, "require_approval", schema=SCHEMA)
    # Notification type checks stay widened: see module docstring.
