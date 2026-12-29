"""Cited summary versions (#489).

Revision ID: f468c0ffee024
Revises: f467c0ffee023

2026-12-29 cited-summary lot. One append-only table: a regeneration
inserts the next version per pad, never updates or deletes a previous
row, so the history stays intact. Additive only: one new table,
rollback drops it. Idempotent like the other f4xx lots: a fresh
database bootstraps the table from ORM metadata and stamps head
without replaying this file; a pre-applied table is detected and left
alone.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f469c0ffee025"
down_revision: Union[str, Sequence[str], None] = "f468c0ffee024"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"
TABLE = "pad_cited_summaries"


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE in _tables(bind):
        return
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "pad_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.pads.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("model", sa.String(120), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("short", postgresql.JSONB(), nullable=False),
        sa.Column("detailed", postgresql.JSONB(), nullable=False),
        sa.Column("coverage_cited", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("coverage_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rejected", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("generated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("pad_id", "version", name="uq_pad_cited_summaries_pad_version"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_pad_cited_summaries_pad_id", TABLE, ["pad_id"], schema=SCHEMA,
    )


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE in _tables(bind):
        op.drop_table(TABLE, schema=SCHEMA)
