"""add pad provenance columns (source_type/author/transform/ingested_at)

Issue #121: source_url alone cannot say whether a pad is a verbatim
transcript, an OCR'd PDF or an agent summary. Backfill derives the
type from the existing source_url host where unambiguous and stamps
ingested_at from created_at; everything else stays NULL (unknown),
never fabricated.

Revision ID: d7e9a1c3f5b8
Revises: c9d2e5f7a1b3
Create Date: 2026-12-15 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d7e9a1c3f5b8"
down_revision: Union[str, None] = "c9d2e5f7a1b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"


def upgrade() -> None:
    # Guarded for startup-migration replay on unstamped create_all databases
    # (see database/migration_runner.py); old-schema behaviour unchanged.
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("pads", schema=SCHEMA)}
    for name, column in (
        ("source_type", sa.Column("source_type", sa.String(30), nullable=True)),
        ("source_author", sa.Column("source_author", sa.String(200), nullable=True)),
        ("source_transform", sa.Column("source_transform", sa.String(60), nullable=True)),
        ("ingested_at", sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=True)),
    ):
        if name not in columns:
            op.add_column("pads", column, schema=SCHEMA)
    # Only fill still-unknown provenance: replaying on a current schema
    # must never overwrite values recorded since.
    op.execute(
        f"""
        UPDATE {SCHEMA}.pads
        SET source_type = CASE
                WHEN source_url ILIKE '%youtube.com%' OR source_url ILIKE '%youtu.be%' THEN 'youtube'
                WHEN source_url ILIKE '%reddit.com%' THEN 'reddit'
                WHEN source_url ILIKE '%.pdf%' THEN 'pdf'
                ELSE 'web'
            END,
            ingested_at = created_at
        WHERE source_url IS NOT NULL AND source_url <> ''
          AND source_type IS NULL
        """
    )

def downgrade() -> None:
    op.drop_column("pads", "ingested_at", schema=SCHEMA)
    op.drop_column("pads", "source_transform", schema=SCHEMA)
    op.drop_column("pads", "source_author", schema=SCHEMA)
    op.drop_column("pads", "source_type", schema=SCHEMA)
