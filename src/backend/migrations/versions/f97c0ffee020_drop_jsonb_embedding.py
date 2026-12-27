"""Drop pad_embeddings.embedding (JSONB): pgvector is the only storage (#26).

Revision ID: f97c0ffee020
Revises: f96c0ffee019

2026-12-27, Gitea #26. Since a1b2c3d4e5f6 every chunk was written
twice: the legacy ``embedding`` JSONB array and ``embedding_vec``
vector(768). Every reader now goes through ``embedding_vec`` (the
``RAG_PGVECTOR`` flag is removed in the same change) and the JSONB
copy is dead weight -- roughly the same size as the vector column
again, detoasted for nothing by any query that touched it. Prod on
2026-12-27: 46,140 chunks, 0 with ``embedding_vec`` NULL.

Upgrade, in order:

1. backfill ``embedding_vec`` from the JSONB array where the vector is
   still NULL and the array has exactly 768 entries (the only shape
   pgvector accepts) -- a database that skipped the old
   ``scripts/backfill-pgvector.py`` loses nothing usable;
2. ``RAISE NOTICE`` the number of rows still without a vector
   (wrong-dimension JSONB, unusable by pgvector): their
   ``chunk_text`` is kept, so the next indexing pass re-embeds them;
3. ``DROP COLUMN embedding``.

Reversibility, honestly: the downgrade re-adds ``embedding`` JSONB
NOT NULL and fills it from ``embedding_vec`` (``vector::text`` is a
JSON array literal), ``'[]'`` where the vector is NULL. Every
768-dimension chunk round-trips (as float32, the precision pgvector
stores); a wrong-dimension JSONB vector is lost at the drop -- it
could never be searched anyway, and there were 0 such rows in prod
on 2026-12-27. ``chunk_text`` is never touched either way.

Idempotent and guarded by inspect like the other f9x revisions: a
schema bootstrapped from current ORM metadata (no ``embedding``
column) makes the upgrade a no-op, and a downgrade with the column
already present does nothing. Off PostgreSQL (SQLite harnesses) the
vector casts do not exist: the column is dropped/re-added without the
backfill.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f97c0ffee020"
down_revision: Union[str, Sequence[str], None] = "f96c0ffee019"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"
TABLE = "pad_embeddings"
COLUMN = "embedding"
DIM = 768

_BACKFILL_SQL = f"""
UPDATE {SCHEMA}.{TABLE}
   SET embedding_vec = {COLUMN}::text::vector
 WHERE embedding_vec IS NULL
   AND jsonb_typeof({COLUMN}) = 'array'
   AND jsonb_array_length({COLUMN}) = {DIM}
"""

_NOTICE_SQL = f"""
DO $notice$
DECLARE
    remaining bigint;
BEGIN
    SELECT count(*) INTO remaining
      FROM {SCHEMA}.{TABLE}
     WHERE embedding_vec IS NULL;
    RAISE NOTICE
        'f97c0ffee020: % pad_embeddings row(s) without a {DIM}-dim vector '
        '(wrong-dimension JSONB dropped; chunk_text kept, re-embeddable)',
        remaining;
END
$notice$
"""

_RESTORE_SQL = f"""
UPDATE {SCHEMA}.{TABLE}
   SET {COLUMN} = CASE
       WHEN embedding_vec IS NOT NULL THEN embedding_vec::text::jsonb
       ELSE '[]'::jsonb
   END
"""


def _columns(bind):
    inspector = sa.inspect(bind)
    if TABLE not in set(inspector.get_table_names(schema=SCHEMA)):
        return None
    return {col["name"] for col in inspector.get_columns(TABLE, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    columns = _columns(bind)
    if columns is None or COLUMN not in columns:
        return
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text(_BACKFILL_SQL))
        bind.execute(sa.text(_NOTICE_SQL))
    with op.batch_alter_table(TABLE, schema=SCHEMA) as batch:
        batch.drop_column(COLUMN)


def downgrade() -> None:
    bind = op.get_bind()
    columns = _columns(bind)
    if columns is None or COLUMN in columns:
        return
    postgres = bind.dialect.name == "postgresql"
    column_type = postgresql.JSONB() if postgres else sa.JSON()
    with op.batch_alter_table(TABLE, schema=SCHEMA) as batch:
        batch.add_column(sa.Column(COLUMN, column_type, nullable=True))
    if postgres:
        bind.execute(sa.text(_RESTORE_SQL))
    else:
        # SQLite stores embedding_vec as its '[...]' text literal,
        # which is already a JSON array.
        bind.execute(sa.text(
            f"UPDATE {SCHEMA}.{TABLE} "
            f"SET {COLUMN} = COALESCE(embedding_vec, '[]')"
        ))
    with op.batch_alter_table(TABLE, schema=SCHEMA) as batch:
        batch.alter_column(
            COLUMN, existing_type=column_type, nullable=False,
        )
