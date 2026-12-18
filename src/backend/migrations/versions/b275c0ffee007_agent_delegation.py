"""traceable agent delegation mandates (#275)

Revision ID: b275c0ffee007
Revises: a260c0ffee006

Additive and reversible: ``mcp_api_keys`` and ``api_tokens`` gain
``delegated_from_id`` (self-FK, NULL for every existing credential),
``allow_delegation`` (boolean, default false: no existing credential
can mint a delegate until its owner opts in) and ``delegation_depth``
(0 for roots, capped at 3 by check constraint). The upgrade changes
no behaviour for existing keys/tokens.

Idempotent like the budget/approval lots: CI bootstraps ORM metadata
before stamping, so columns/indexes/constraints may already exist.
The downgrade drops the three columns; delegate rows minted in the
meantime become plain root credentials, which is why downgrading
after delegating should be paired with revoking the delegates first
(their mandates are in the agent journal).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "b275c0ffee007"
down_revision: Union[str, None] = "a260c0ffee006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"
_TABLES = ("mcp_api_keys", "api_tokens")


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def _columns(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=SCHEMA)}


def _indexes(bind, table):
    return {i["name"] for i in sa.inspect(bind).get_indexes(table, schema=SCHEMA)}


def _checks(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_check_constraints(table, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    for table in _TABLES:
        if table not in tables:
            continue
        columns = _columns(bind, table)
        if "delegated_from_id" not in columns:
            op.add_column(
                table,
                sa.Column(
                    "delegated_from_id", postgresql.UUID(as_uuid=True),
                    sa.ForeignKey(f"{SCHEMA}.{table}.id", ondelete="CASCADE"),
                    nullable=True),
                schema=SCHEMA,
            )
        if "allow_delegation" not in columns:
            op.add_column(
                table,
                sa.Column("allow_delegation", sa.Boolean(), nullable=False,
                          server_default=sa.text("false")),
                schema=SCHEMA,
            )
        if "delegation_depth" not in columns:
            op.add_column(
                table,
                sa.Column("delegation_depth", sa.Integer(), nullable=False,
                          server_default=sa.text("0")),
                schema=SCHEMA,
            )
        index = f"ix_{table}_delegated_from_id"
        if index not in _indexes(bind, table):
            op.create_index(index, table, ["delegated_from_id"], schema=SCHEMA)
        constraint = f"ck_{table}_delegation_depth"
        if constraint not in _checks(bind, table):
            op.create_check_constraint(
                constraint, table,
                "delegation_depth >= 0 AND delegation_depth <= 3",
                schema=SCHEMA,
            )


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    for table in _TABLES:
        if table not in tables:
            continue
        columns = _columns(bind, table)
        for column in ("delegation_depth", "allow_delegation",
                       "delegated_from_id"):
            if column in columns:
                op.drop_column(table, column, schema=SCHEMA)
