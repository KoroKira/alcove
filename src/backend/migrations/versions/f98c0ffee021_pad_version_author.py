"""Pad version author/reason: git-like history for API/MCP writes.

Revision ID: f98c0ffee021
Revises: f97c0ffee020

2026-12-28. Every API/MCP edit/replace/archive/restore snapshots the
previous pad data as an immutable PadVersion; these columns record who
(author_id, author_type session|api_token|mcp|system) and why (reason,
free detail) alongside the existing snapshot_reason machine code and
created_at. Nullable: historical rows keep NULL (author unknown).
Guarded/idempotent like the other f9x revisions.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f98c0ffee021"
down_revision: Union[str, Sequence[str], None] = "f97c0ffee020"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"
TABLE = "pad_versions"


def _columns(bind):
    inspector = sa.inspect(bind)
    if TABLE not in set(inspector.get_table_names(schema=SCHEMA)):
        return None
    return {col["name"] for col in inspector.get_columns(TABLE, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    columns = _columns(bind)
    if columns is None:
        return
    postgres = bind.dialect.name == "postgresql"
    uuid_type = postgresql.UUID(as_uuid=True) if postgres else sa.String(36)
    with op.batch_alter_table(TABLE, schema=SCHEMA) as batch:
        if "author_id" not in columns:
            batch.add_column(sa.Column("author_id", uuid_type, nullable=True))
        if "author_type" not in columns:
            batch.add_column(sa.Column("author_type", sa.String(20), nullable=True))
        if "reason" not in columns:
            batch.add_column(sa.Column("reason", sa.Text(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    columns = _columns(bind)
    if columns is None:
        return
    with op.batch_alter_table(TABLE, schema=SCHEMA) as batch:
        for name in ("reason", "author_type", "author_id"):
            if name in columns:
                batch.drop_column(name)
