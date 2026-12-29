"""Pad card banners: custom image or chosen generated motif.

Revision ID: f467c0ffee023
Revises: f466c0ffee022

2026-12-29 banners lot. One row per pad, written only when the
owner/editor picks a custom image or an explicit generated
motif/palette; absence of a row means the card shows the deterministic
front-generated banner ('auto'). Mirrors ``pad_covers``: additive
table, no backfill, ON DELETE CASCADE from pads.

Additive only: one new table, rollback drops it. Idempotent like the
other f9x/f4xx lots: a fresh database bootstraps the table from ORM
metadata and stamps head without replaying this file; a pre-applied
table is detected and left alone.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f467c0ffee023"
down_revision: Union[str, Sequence[str], None] = "f466c0ffee022"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"
TABLE = "pad_banners"


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE in _tables(bind):
        return
    op.create_table(
        TABLE,
        sa.Column(
            "pad_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.pads.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("motif", sa.String(40), nullable=True),
        sa.Column("palette", sa.String(40), nullable=True),
        sa.Column(
            "seed_salt", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("image", sa.LargeBinary(), nullable=True),
        sa.Column("image_mime", sa.String(40), nullable=True),
        sa.Column("image_hash", sa.String(64), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint(
            "mode IN ('generated', 'custom')", name="ck_pad_banners_mode"
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE in _tables(bind):
        op.drop_table(TABLE, schema=SCHEMA)
