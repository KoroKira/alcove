"""Idempotency scope + bounded expiry for MCP/API writes (#264)

Revision ID: a264c0ffee006
Revises: f255c0ffee005

``idempotency_records`` already backs the versioned-API pad writes.
This lot extends the same table to the MCP write tools and bounds it:

- ``scope`` distinguishes credentials of one user (``mcp-key:<id>``,
  ``api-token:<id>``, ``mcp-user``, ``session``); pre-existing rows
  keep ``''`` and stay replayable through the legacy-scope fallback.
  The unique constraint gains ``scope`` so the same key string under
  two API keys is two logical operations.
- ``expires_at`` bounds retention to 7 days from creation; existing
  rows are backfilled from ``created_at`` (rows already older than
  the TTL become immediately reusable/purgeable, never replayed).

Additive and idempotent like the previous lots: CI bootstraps ORM
metadata before stamping, so columns/constraints may already exist
in their final shape.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a264c0ffee006"
down_revision: Union[str, None] = "f255c0ffee005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"
TABLE = "idempotency_records"
OLD_UNIQUE = "uq_idempotency_principal_operation_key"
NEW_UNIQUE = "uq_idempotency_principal_scope_operation_key"
NEW_COLUMNS = ("principal_id", "scope", "operation", "idempotency_key")
OLD_COLUMNS = ("principal_id", "operation", "idempotency_key")


def _columns(bind):
    return {c["name"]: c for c in sa.inspect(bind).get_columns(TABLE, schema=SCHEMA)}


def _uniques(bind):
    return {
        uc["name"]: tuple(uc["column_names"])
        for uc in sa.inspect(bind).get_unique_constraints(TABLE, schema=SCHEMA)
    }


def _indexes(bind):
    return {ix["name"] for ix in sa.inspect(bind).get_indexes(TABLE, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(sa.inspect(bind).get_table_names(schema=SCHEMA)):
        return
    columns = _columns(bind)
    if "scope" not in columns:
        op.add_column(
            TABLE,
            sa.Column("scope", sa.String(120), nullable=False, server_default=""),
            schema=SCHEMA,
        )
    elif columns["scope"]["nullable"]:
        op.execute(
            f"UPDATE {SCHEMA}.{TABLE} SET scope = '' WHERE scope IS NULL"
        )
        op.alter_column(TABLE, "scope", nullable=False, schema=SCHEMA)
    if "expires_at" not in _columns(bind):
        op.add_column(
            TABLE,
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            schema=SCHEMA,
        )
    op.execute(
        f"UPDATE {SCHEMA}.{TABLE} "
        "SET expires_at = created_at + INTERVAL '7 days' "
        "WHERE expires_at IS NULL AND created_at IS NOT NULL"
    )
    uniques = _uniques(bind)
    if NEW_COLUMNS not in uniques.values():
        for name, cols in uniques.items():
            if cols == OLD_COLUMNS and name:
                op.drop_constraint(name, TABLE, schema=SCHEMA, type_="unique")
        op.create_unique_constraint(
            NEW_UNIQUE, TABLE, list(NEW_COLUMNS), schema=SCHEMA
        )
    if "ix_idempotency_expires_at" not in _indexes(bind):
        op.create_index(
            "ix_idempotency_expires_at", TABLE, ["expires_at"], schema=SCHEMA
        )


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(sa.inspect(bind).get_table_names(schema=SCHEMA)):
        return
    if "ix_idempotency_expires_at" in _indexes(bind):
        op.drop_index("ix_idempotency_expires_at", TABLE, schema=SCHEMA)
    uniques = _uniques(bind)
    if OLD_COLUMNS not in uniques.values():
        for name, cols in uniques.items():
            if cols == NEW_COLUMNS and name:
                op.drop_constraint(name, TABLE, schema=SCHEMA, type_="unique")
        # The same key may legitimately exist under several scopes;
        # the old constraint cannot represent that. Idempotency rows
        # are a bounded replay cache, so keep the most recent row per
        # (principal, operation, key) and drop the scoped duplicates
        # instead of failing the rollback.
        if "scope" in _columns(bind):
            op.execute(
                f"DELETE FROM {SCHEMA}.{TABLE} WHERE id IN ("
                "SELECT id FROM ("
                "SELECT id, ROW_NUMBER() OVER ("
                "PARTITION BY principal_id, operation, idempotency_key "
                "ORDER BY created_at DESC NULLS LAST, id DESC"
                f") AS rn FROM {SCHEMA}.{TABLE}"
                ") ranked WHERE rn > 1)"
            )
        op.create_unique_constraint(
            OLD_UNIQUE, TABLE, list(OLD_COLUMNS), schema=SCHEMA
        )
    columns = _columns(bind)
    for name in ("expires_at", "scope"):
        if name in columns:
            op.drop_column(TABLE, name, schema=SCHEMA)
