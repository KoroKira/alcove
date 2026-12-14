"""pgvector: extension + embedding_vec/embedding_model columns (Phase C).

Dual-write phase: JSONB stays authoritative for reads until RAG_PGVECTOR
is flipped. Requires the pgvector/pgvector Postgres image.

Revision ID: a1b2c3d4e5f6
Revises: e9b7f05c14a2
"""
from typing import Sequence, Union

from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, Sequence[str], None] = "e9b7f05c14a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    # IF NOT EXISTS: the CI legacy fixture synthesizes schema from current
    # ORM metadata (columns already present) before stamping an old rev.
    op.execute(
        "ALTER TABLE pad_ws.pad_embeddings "
        "ADD COLUMN IF NOT EXISTS embedding_vec vector(768)"
    )
    op.execute(
        "ALTER TABLE pad_ws.pad_embeddings "
        "ADD COLUMN IF NOT EXISTS embedding_model VARCHAR(100) "
        "NOT NULL DEFAULT 'nomic-embed-text'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE pad_ws.pad_embeddings DROP COLUMN IF EXISTS embedding_model")
    op.execute("ALTER TABLE pad_ws.pad_embeddings DROP COLUMN IF EXISTS embedding_vec")
    # Extension intentionally kept: dropping it would fail if anything else
    # adopted vector columns meanwhile, and it is harmless when unused.
