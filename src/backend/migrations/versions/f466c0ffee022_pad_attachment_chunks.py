"""Attachment search chunks: extracted PDF/DOCX text per pad (#466).

Revision ID: f466c0ffee022
Revises: f465c0ffee021

One row per bounded chunk of an embedded PDF/DOCX attachment, tied
to its parent pad (FK CASCADE). Search joins pads and applies the
pad read boundary, so no owner column is duplicated here. The
folded-text trigram GIN mirrors pads.search_text. Additive only:
one new table, rollback drops it. Idempotent like the previous
lots: fresh databases bootstrap the table from ORM metadata and
stamp head without replaying this file; a pre-applied table is
detected and left alone. No backfill in the migration: extraction
is CPU work, run scripts/backfill-attachment-search.py in bounded
batches at an operator-chosen rate.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f466c0ffee022"
down_revision: Union[str, Sequence[str], None] = "f465c0ffee021"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names(schema=SCHEMA))
    if "pad_attachment_chunks" in tables:
        return
    op.create_table(
        "pad_attachment_chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("pad_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attachment_key", sa.String(64), nullable=False),
        sa.Column("attachment_name", sa.String(255), nullable=False),
        sa.Column("mime", sa.String(100), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("section", sa.String(500), nullable=True),
        sa.Column("chunk_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("text_folded", sa.Text(), nullable=False),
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
        sa.UniqueConstraint(
            "pad_id", "attachment_key", "chunk_index",
            name="uq_pad_attachment_chunks_pad_key_index",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_pad_attachment_chunks_pad_id",
        "pad_attachment_chunks",
        ["pad_id"],
        schema=SCHEMA,
    )
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
        op.execute(
            "CREATE INDEX IF NOT EXISTS "
            "ix_pad_attachment_chunks_folded_trgm "
            f"ON {SCHEMA}.pad_attachment_chunks "
            "USING gin (text_folded gin_trgm_ops)"
        )


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names(schema=SCHEMA))
    if "pad_attachment_chunks" in tables:
        op.drop_table("pad_attachment_chunks", schema=SCHEMA)
