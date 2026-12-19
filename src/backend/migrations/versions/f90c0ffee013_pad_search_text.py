"""Pad search: materialized search text for common-word queries.

Revision ID: f90c0ffee013
Revises: f89c0ffee012

2026-12-19 perf lot. The pg_trgm expression index
(f75c0ffee008) made distinctive dashboard searches probe in
20-90 ms, but a common word still rechecked every trigram
candidate by extracting + lowering its JSONB content: measured on
the real 5,320-pad / 1.39 GB library (aggregates only), 'projet'
(1,222 candidates, 91 matches) took ~2.7 s and 'document' (4,117
candidates, 3,591 matches) ~6.5-6.9 s, while both bitmap index
scans take <10 ms. The search text -- lower(document content),
lower(data::text) for other pad types, the exact expression the
index was built on -- is now materialized in a `search_text`
column by a BEFORE INSERT / UPDATE OF data, pad_type trigger,
lz4-compressed where the PostgreSQL build supports it, with its
own trigram GIN index. The candidate recheck then detoasts that
column (~0.1 ms/candidate on the fixture) instead of the JSONB
content (~1.7-2.2 ms/candidate), and the reader additionally
bounds the probe and falls back to an ordered scan for dense
terms, so results, order and excerpts are unchanged (match_pad()
stays the authority). NULL = not materialized yet: the reader
keeps the legacy expression path while any row is NULL, guarded
by the partial index below.

Additive only: one column, three indexes, one function, one
trigger; pad data is never touched and rollback drops all of it.
The column duplicates the pad text (lz4: roughly half the logical
size on the fixture); the expression index stays for the
hybrid-search/MCP consumers that still query it. Idempotent like
the previous lots: fresh databases bootstrap column/indexes/
trigger from ORM metadata (after_create DDL in pad_model.py) and
stamp head without replaying this file; the deploy ritual may
also pre-apply column/trigger/backfill/indexes in batches before
the container swap, in which case the backfill below matches zero
rows and the index builds no-op. On a database where neither
happened, the backfill is one UPDATE over unmaterialized rows
(extrapolated ~20-40 s at the real library's scale) and the
indexes build CONCURRENTLY.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f90c0ffee013"
down_revision: Union[str, Sequence[str], None] = "f89c0ffee012"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"

# Frozen copies of the DDL declared in database/models/pad_model.py.
_FUNCTION_SQL = r"""
CREATE OR REPLACE FUNCTION pad_ws.pads_search_text_refresh() RETURNS trigger
LANGUAGE plpgsql AS $func$
BEGIN
    IF NEW.pad_type = 'document' THEN
        NEW.search_text := lower(coalesce(NEW.data ->> 'content', ''));
    ELSE
        NEW.search_text := lower(NEW.data::text);
    END IF;
    RETURN NEW;
END;
$func$
"""

_COMPRESSION_SQL = r"""
DO $do$
BEGIN
    BEGIN
        ALTER TABLE pad_ws.pads
            ALTER COLUMN search_text SET COMPRESSION lz4;
    EXCEPTION WHEN OTHERS THEN
        RAISE NOTICE 'search_text lz4 compression unavailable';
    END;
END
$do$
"""

_BACKFILL_SQL = r"""
UPDATE pad_ws.pads SET search_text =
    CASE WHEN pad_type = 'document'
         THEN lower(coalesce(data ->> 'content', ''))
         ELSE lower(data::text) END
WHERE search_text IS NULL
"""

_INDEXES = (
    (
        "ix_pads_search_text_trgm",
        "ON pad_ws.pads USING gin (search_text gin_trgm_ops)",
    ),
    (
        "ix_pads_search_text_null",
        "ON pad_ws.pads (id) WHERE search_text IS NULL",
    ),
    (
        "ix_pads_created_at_id",
        "ON pad_ws.pads (created_at, id)",
    ),
)


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def _columns(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    if "pads" not in _tables(bind):
        return
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    if "search_text" not in _columns(bind, "pads"):
        op.add_column(
            "pads",
            sa.Column("search_text", sa.Text(), nullable=True),
            schema=SCHEMA,
        )
    # Best effort: lz4 where the build supports it, default pglz
    # otherwise (correct either way, just a slower recheck). Must
    # run before the backfill so backfilled rows are lz4 too.
    op.execute(_COMPRESSION_SQL)
    op.execute(_FUNCTION_SQL)
    op.execute("DROP TRIGGER IF EXISTS pads_search_text_refresh ON pad_ws.pads")
    op.execute(
        "CREATE TRIGGER pads_search_text_refresh "
        "BEFORE INSERT OR UPDATE OF data, pad_type ON pad_ws.pads "
        "FOR EACH ROW EXECUTE FUNCTION pad_ws.pads_search_text_refresh()"
    )
    op.execute(_BACKFILL_SQL)
    # CONCURRENTLY cannot run inside a transaction; autocommit block
    # keeps writes flowing while the indexes build over existing pads.
    with op.get_context().autocommit_block():
        for name, definition in _INDEXES:
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} "
                f"{definition}"
            )


def downgrade() -> None:
    bind = op.get_bind()
    if "pads" not in _tables(bind):
        return
    with op.get_context().autocommit_block():
        for name, _definition in _INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS pad_ws.{name}")
    op.execute("DROP TRIGGER IF EXISTS pads_search_text_refresh ON pad_ws.pads")
    op.execute("DROP FUNCTION IF EXISTS pad_ws.pads_search_text_refresh()")
    if "search_text" in _columns(bind, "pads"):
        op.drop_column("pads", "search_text", schema=SCHEMA)
