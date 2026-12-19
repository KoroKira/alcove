"""Pad covers: cached JPEG renders derived from source PDFs.

Revision ID: f89c0ffee012
Revises: f88c0ffee011

2026-12-19 covers lot. The first markdown image of 4,670 document
pads in the real library is a relative ``../media/page<N>.jpg`` ref
whose files were never imported, so dashboard cover extraction
accepted none of them. The cover is now derived lazily by rendering
page N of the pad's https PDF ``source_url`` (SSRF-hardened fetch,
see services/pad_cover.py) and cached in this table, one row per pad,
instead of ``pads.thumbnail_url`` so the pad list never ships data
URIs. No backfill: rows appear as cards are viewed, or ahead of time
via scripts/backfill-pad-covers.py at an operator-chosen rate.

Additive only: one new table, rollback drops it. Idempotent like the
previous lots: fresh databases bootstrap the table from ORM metadata
and stamp head without replaying this file; a pre-applied table is
detected and left alone.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f89c0ffee012"
down_revision: Union[str, Sequence[str], None] = "f88c0ffee011"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names(schema=SCHEMA))
    if "pad_covers" in tables:
        return
    op.create_table(
        "pad_covers",
        sa.Column("pad_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column("jpeg", sa.LargeBinary(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["pad_id"], [f"{SCHEMA}.pads.id"], ondelete="CASCADE"
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names(schema=SCHEMA))
    if "pad_covers" in tables:
        op.drop_table("pad_covers", schema=SCHEMA)
