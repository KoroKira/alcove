"""Capture inbox (#501): pending-triage flag + governed suggestion agent.

Revision ID: f501c0ffee501
Revises: f472c0ffee028

2026-12-29 capture inbox lot. Additive only:

- ``pads.inbox_captured`` / ``inbox_triaged_at`` / ``inbox_proposal_id``:
  a capture lands with ``inbox_captured=true`` and
  ``inbox_triaged_at=NULL`` (still in the inbox); triaging (bulk
  validate or dismiss) stamps ``inbox_triaged_at``. ``inbox_proposal_id``
  is a plain, unenforced pointer (no FK, same convention as
  ``verified_version_id``) to the ``agent_write_proposals`` row the
  suggestion agent filed for this capture, so the inbox list never
  scans ``arguments`` JSON to find it.
- ``capture_agents``: one row per owner, the governance anchor for the
  bounded, local, no-LLM suggestion agent (folder/tags/duplicate/
  excerpt) -- reuses ``KeyBudgetColumns``/``services.key_budgets`` for
  the daily cap and ``revoked_at`` for the owner's stop gesture,
  exactly like an MCP key, instead of a second budget/revocation
  mechanism.
- ``agent_write_proposals.source`` gains the ``capture_agent`` value
  (CHECK constraint widened) so a capture's folder/tags/duplicate/
  excerpt suggestion is one more row in the existing human-approval
  queue (#260), replayed/journaled/revoked by the same code path as
  an MCP key's proposals.

Rollback drops the new table and columns, deletes capture_agent
proposals (they are this feature's own rows and would violate the
narrowed constraint) and narrows the constraint back.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f501c0ffee501"
down_revision: Union[str, Sequence[str], None] = "f472c0ffee028"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"
PADS_TABLE = "pads"
AGENT_TABLE = "capture_agents"
PROPOSALS_TABLE = "agent_write_proposals"

_PAD_COLUMNS = (
    ("inbox_captured", sa.Boolean(), False, sa.text("false")),
    ("inbox_triaged_at", sa.DateTime(timezone=True), True, None),
    ("inbox_proposal_id", postgresql.UUID(as_uuid=True), True, None),
)

_OLD_SOURCES = ("mcp", "api_token")
_NEW_SOURCES = ("mcp", "api_token", "capture_agent")


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def _columns(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=SCHEMA)}


def _check_sql(column: str, values: tuple) -> str:
    return "%s IN (%s)" % (column, ", ".join("'%s'" % v for v in values))


def upgrade() -> None:
    bind = op.get_bind()
    existing_tables = _tables(bind)

    if PADS_TABLE in existing_tables:
        existing = _columns(bind, PADS_TABLE)
        for name, type_, nullable, server_default in _PAD_COLUMNS:
            if name not in existing:
                op.add_column(
                    PADS_TABLE,
                    sa.Column(name, type_, nullable=nullable, server_default=server_default),
                    schema=SCHEMA,
                )
        op.create_index(
            "ix_pads_inbox_pending",
            PADS_TABLE,
            ["owner_id", sa.text("created_at DESC")],
            schema=SCHEMA,
            postgresql_where=sa.text(
                "inbox_captured AND inbox_triaged_at IS NULL AND deleted_at IS NULL"
            ),
            if_not_exists=True,
        )

    if AGENT_TABLE not in existing_tables:
        op.create_table(
            AGENT_TABLE,
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "owner_id", postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
                nullable=False, unique=True,
            ),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("daily_call_limit", sa.Integer(), nullable=True),
            sa.Column("daily_write_limit", sa.Integer(), nullable=True),
            sa.Column("daily_pad_limit", sa.Integer(), nullable=True),
            sa.Column("usage_day", sa.Date(), nullable=True),
            sa.Column("calls_today", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("writes_today", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("pads_today", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            schema=SCHEMA,
        )

    if PROPOSALS_TABLE in existing_tables:
        inspector = sa.inspect(bind)
        constraint_names = {
            c["name"] for c in inspector.get_check_constraints(PROPOSALS_TABLE, schema=SCHEMA)
        }
        if "ck_agent_proposals_source" in constraint_names:
            op.drop_constraint(
                "ck_agent_proposals_source", PROPOSALS_TABLE, schema=SCHEMA, type_="check"
            )
        op.create_check_constraint(
            "ck_agent_proposals_source", PROPOSALS_TABLE,
            _check_sql("source", _NEW_SOURCES), schema=SCHEMA,
        )


def downgrade() -> None:
    bind = op.get_bind()
    existing_tables = _tables(bind)

    if PROPOSALS_TABLE in existing_tables:
        # capture_agent proposals are this feature's own rows; they
        # cannot survive the narrowed CHECK, so rollback removes them.
        bind.execute(sa.text(
            f"DELETE FROM {SCHEMA}.{PROPOSALS_TABLE} "
            "WHERE source = 'capture_agent'"))
        inspector = sa.inspect(bind)
        constraint_names = {
            c["name"] for c in inspector.get_check_constraints(PROPOSALS_TABLE, schema=SCHEMA)
        }
        if "ck_agent_proposals_source" in constraint_names:
            op.drop_constraint(
                "ck_agent_proposals_source", PROPOSALS_TABLE, schema=SCHEMA, type_="check"
            )
        op.create_check_constraint(
            "ck_agent_proposals_source", PROPOSALS_TABLE,
            _check_sql("source", _OLD_SOURCES), schema=SCHEMA,
        )

    if AGENT_TABLE in existing_tables:
        op.drop_table(AGENT_TABLE, schema=SCHEMA)

    if PADS_TABLE in existing_tables:
        op.drop_index("ix_pads_inbox_pending", table_name=PADS_TABLE, schema=SCHEMA, if_exists=True)
        existing = _columns(bind, PADS_TABLE)
        for name, _type, _nullable, _default in reversed(_PAD_COLUMNS):
            if name in existing:
                op.drop_column(PADS_TABLE, name, schema=SCHEMA)
