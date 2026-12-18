"""per-key daily budgets for MCP keys and API tokens (#262)

Revision ID: e262c0ffee004
Revises: d62c0ffee003

Additive and reversible:
- adds nullable daily ceilings (calls / writes / pads) plus UTC-day
  usage counters to ``mcp_api_keys`` and ``api_tokens``. NULL ceiling
  = unlimited, which is every existing key, so the upgrade changes no
  behaviour until an owner sets a ceiling in Settings;
- widens the notification type checks with ``key_budget`` (80 % /
  100 % ceiling alerts).

Idempotent like the workspace-strict lots: CI bootstraps ORM metadata
before stamping, so columns/constraints may already exist. The
downgrade drops only the budget columns; the widened notification
check stays (narrowing it would require deleting key_budget
notifications, and a wider check is harmless for older code).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "e262c0ffee004"
down_revision: Union[str, None] = "d62c0ffee003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"

_BUDGET_COLUMNS = (
    ("daily_call_limit", sa.Integer(), True, None),
    ("daily_write_limit", sa.Integer(), True, None),
    ("daily_pad_limit", sa.Integer(), True, None),
    ("usage_day", sa.Date(), True, None),
    ("calls_today", sa.Integer(), False, "0"),
    ("writes_today", sa.Integer(), False, "0"),
    ("pads_today", sa.Integer(), False, "0"),
)

_TABLES = (
    ("mcp_api_keys", "ck_mcp_api_keys_daily_limits"),
    ("api_tokens", "ck_api_tokens_daily_limits"),
)

_LIMIT_CHECK = (
    "(daily_call_limit IS NULL OR daily_call_limit > 0) AND "
    "(daily_write_limit IS NULL OR daily_write_limit > 0) AND "
    "(daily_pad_limit IS NULL OR daily_pad_limit > 0)"
)

_NOTIFICATION_TYPES = (
    "pad_shared", "pad_share_removed", "agent_write",
    "invitation_request", "invitation_accepted", "key_budget",
    "mention", "comment",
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
    for table, constraint in _TABLES:
        if table not in tables:
            continue
        existing = _columns(bind, table)
        for name, type_, nullable, server_default in _BUDGET_COLUMNS:
            if name in existing:
                continue
            op.add_column(
                table,
                sa.Column(
                    name, type_, nullable=nullable,
                    server_default=sa.text(server_default) if server_default else None,
                ),
                schema=SCHEMA,
            )
        if constraint not in _checks(bind, table):
            op.create_check_constraint(constraint, table, _LIMIT_CHECK, schema=SCHEMA)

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
    for table, constraint in _TABLES:
        if table not in tables:
            continue
        if constraint in _checks(bind, table):
            op.drop_constraint(constraint, table, schema=SCHEMA, type_="check")
        existing = _columns(bind, table)
        for name, _type, _nullable, _default in reversed(_BUDGET_COLUMNS):
            if name in existing:
                op.drop_column(table, name, schema=SCHEMA)
    # Notification type checks stay widened: see module docstring.
