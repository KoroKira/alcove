"""RAG chunks: materialized folded chunk text + trigram index.

Revision ID: f88c0ffee011
Revises: f87c0ffee010

2026-12-19 perf lot. The lexical half of /rag/knn regex-scanned
every indexed chunk per assistant question (chunk_text ~*
accent_regex per term): measured on the real library (33,969
chunks, 85 M chars) ~0.35 s for one term, ~0.55-0.7 s multi-term,
before the semantic half and the LLM even start. Chunks now carry
chunk_text_folded = lower(unaccent(chunk_text)), maintained by a
BEFORE INSERT / UPDATE OF chunk_text trigger, with a pg_trgm GIN
index on it. The reader prefilters with one folded LIKE per term,
keeps the accent regex as the exact recheck and orders by ctid
(the legacy seq-scan heap order), so the LIMIT 500 truncation and
every result are unchanged; short/non-ASCII terms, unmaterialized
rows and a timed-out prefilter keep the legacy scan.

Additive only: one extension (unaccent, trusted), one column, two
indexes, two functions, one trigger; chunk data is never touched
and rollback drops all of it (the extension stays, like pg_trgm).
Idempotent like the previous lots: fresh databases bootstrap the
column/indexes/trigger from ORM metadata (after_create DDL in
embedding_model.py) and stamp head without replaying this file;
the deploy ritual may also pre-apply column/trigger/backfill/index
before the container swap, in which case the backfill below
matches zero rows and the index builds no-op. On a database where
neither happened, the backfill is one UPDATE over unmaterialized
rows (~17 s at the real library's scale on the fixture) and the
index builds CONCURRENTLY.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f88c0ffee011"
down_revision: Union[str, Sequence[str], None] = "f87c0ffee010"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"

# Frozen copies of the DDL declared in
# database/models/embedding_model.py.
_FOLD_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION pad_ws.fold_chunk_text(t text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS $func$
    SELECT lower(public.unaccent('public.unaccent', t))
$func$
"""

_FOLD_TRIGGER_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION pad_ws.pad_embeddings_chunk_folded_refresh()
RETURNS trigger
LANGUAGE plpgsql AS $func$
BEGIN
    NEW.chunk_text_folded := pad_ws.fold_chunk_text(NEW.chunk_text);
    RETURN NEW;
END;
$func$
"""

_INDEXES = (
    (
        "ix_pad_embeddings_chunk_folded_trgm",
        "ON pad_ws.pad_embeddings USING gin "
        "(chunk_text_folded gin_trgm_ops)",
    ),
    (
        "ix_pad_embeddings_chunk_folded_null",
        "ON pad_ws.pad_embeddings (pad_id) "
        "WHERE chunk_text_folded IS NULL",
    ),
)


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def _columns(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    if "pad_embeddings" not in _tables(bind):
        return
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        "CREATE EXTENSION IF NOT EXISTS unaccent WITH SCHEMA public"
    )
    if "chunk_text_folded" not in _columns(bind, "pad_embeddings"):
        op.add_column(
            "pad_embeddings",
            sa.Column("chunk_text_folded", sa.Text(), nullable=True),
            schema=SCHEMA,
        )
    op.execute(_FOLD_FUNCTION_SQL)
    op.execute(_FOLD_TRIGGER_FUNCTION_SQL)
    op.execute(
        "DROP TRIGGER IF EXISTS pad_embeddings_chunk_folded_refresh "
        "ON pad_ws.pad_embeddings"
    )
    op.execute(
        "CREATE TRIGGER pad_embeddings_chunk_folded_refresh "
        "BEFORE INSERT OR UPDATE OF chunk_text ON pad_ws.pad_embeddings "
        "FOR EACH ROW EXECUTE FUNCTION "
        "pad_ws.pad_embeddings_chunk_folded_refresh()"
    )
    op.execute(
        "UPDATE pad_ws.pad_embeddings "
        "SET chunk_text_folded = pad_ws.fold_chunk_text(chunk_text) "
        "WHERE chunk_text_folded IS NULL"
    )
    # CONCURRENTLY cannot run inside a transaction; autocommit block
    # keeps writes flowing while the index builds over existing rows.
    with op.get_context().autocommit_block():
        for name, definition in _INDEXES:
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} "
                f"{definition}"
            )


def downgrade() -> None:
    bind = op.get_bind()
    if "pad_embeddings" not in _tables(bind):
        return
    with op.get_context().autocommit_block():
        for name, _definition in _INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS pad_ws.{name}")
    op.execute(
        "DROP TRIGGER IF EXISTS pad_embeddings_chunk_folded_refresh "
        "ON pad_ws.pad_embeddings"
    )
    op.execute(
        "DROP FUNCTION IF EXISTS "
        "pad_ws.pad_embeddings_chunk_folded_refresh()"
    )
    op.execute("DROP FUNCTION IF EXISTS pad_ws.fold_chunk_text(text)")
    if "chunk_text_folded" in _columns(bind, "pad_embeddings"):
        op.drop_column(
            "pad_embeddings", "chunk_text_folded", schema=SCHEMA
        )
    # unaccent itself is left installed: dropping an extension other
    # objects may rely on is never part of a rollback.
