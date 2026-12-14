"""pgvector: HNSW cosine index on embedding_vec, built CONCURRENTLY.

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
"""
from typing import Sequence, Union

from alembic import op

revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, Sequence[str], None] = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None

INDEX = "ix_pad_embeddings_embedding_vec_hnsw"


def upgrade() -> None:
    # CONCURRENTLY cannot run inside a transaction; autocommit block keeps
    # writes flowing while the index builds over the backfilled vectors.
    with op.get_context().autocommit_block():
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX} "
            "ON pad_ws.pad_embeddings USING hnsw "
            "(embedding_vec vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS pad_ws.{INDEX}")
