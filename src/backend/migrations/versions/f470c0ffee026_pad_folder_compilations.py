"""Folder compilation versions (#500).

Revision ID: f470c0ffee026
Revises: f469c0ffee025

2026-12-29 folder-compiler lot. One append-only table, keyed by
(owner_id, folder): a regeneration inserts the next version per
folder, never updates or deletes a previous row. Additive only: one
new table, rollback drops it. Idempotent like the other f4xx lots: a
fresh database bootstraps the table from ORM metadata and stamps head
without replaying this file; a pre-applied table is detected and left
alone.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f470c0ffee026"
down_revision: Union[str, Sequence[str], None] = "f469c0ffee025"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"
TABLE = "pad_folder_compilations"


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
            "owner_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("folder", sa.String(80), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("plan", postgresql.JSONB(), nullable=False),
        sa.Column("sections", postgresql.JSONB(), nullable=False),
        sa.Column("holes", postgresql.JSONB(), nullable=False),
        sa.Column("contradictions", postgresql.JSONB(), nullable=False),
        sa.Column("pads_considered", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pads_truncated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sections_truncated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("generated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "owner_id", "folder", "version",
            name="uq_folder_compilations_owner_folder_version",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_folder_compilations_owner_folder", TABLE, ["owner_id", "folder"], schema=SCHEMA,
    )


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE in _tables(bind):
        op.drop_table(TABLE, schema=SCHEMA)
