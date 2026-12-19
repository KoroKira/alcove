"""Pad wikilinks: materialized [[...]] targets per document pad.

Revision ID: f87c0ffee010
Revises: f86c0ffee009

2026-12-19 perf lot. Graph and backlinks loaded the full ``data``
of every readable pad and regex-scanned it on each open: measured
on the real library (5,317 pads, 1.37 G content characters) ~6.4 s
of detoast alone, for 6 wikilinks in total; extracting the links
in SQL per open still cost ~5.5 s because it detoasts everything.
The raw wikilink groups are now materialized in a ``wikilinks``
array column by a BEFORE INSERT / UPDATE OF data, pad_type trigger
applying the exact legacy extraction, so graph edges and backlinks
read a small projection instead (metadata SQL ~11 ms at that
scale). Case folding, name resolution and backlink matching stay
in Python on the stored groups, unchanged.

Additive only: two columns, one function, one trigger; pad data is
never touched and rollback drops all three. Idempotent like the
previous lots: fresh databases bootstrap the columns + trigger
from ORM metadata (after_create DDL in pad_model.py) and stamp
head without replaying this file; the deploy ritual may also
pre-apply columns/trigger/backfill in batches before the
container swap, in which case the backfill below matches zero
rows and startup stays fast. On a database where neither happened,
the backfill is one UPDATE over uncomputed rows (~5 s at the real
library's scale). Readers fall back to the legacy Python
extraction for rows with wikilinks_computed=false.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f87c0ffee010"
down_revision: Union[str, Sequence[str], None] = "f86c0ffee009"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"

_COLUMNS = (
    ("wikilinks", postgresql.ARRAY(sa.Text()), True, None),
    ("wikilinks_computed", sa.Boolean(), False, sa.text("false")),
)

# Frozen copy of the trigger SQL declared in
# database/models/pad_model.py (_WIKILINKS_FUNCTION_SQL). The
# extraction is the exact legacy graph regex \[\[([^\]]+)\]\] in
# the PostgreSQL ARE dialect ([^]] is the negated class containing
# ]), groups raw and in content order.
_FUNCTION_SQL = r"""
CREATE OR REPLACE FUNCTION pad_ws.pads_wikilinks_refresh() RETURNS trigger
LANGUAGE plpgsql AS $func$
BEGIN
    IF NEW.pad_type = 'document'
       AND jsonb_typeof(NEW.data) = 'object'
       AND jsonb_typeof(NEW.data -> 'content') = 'string' THEN
        SELECT coalesce(array_agg(m[1] ORDER BY ord), ARRAY[]::text[])
          INTO NEW.wikilinks
          FROM regexp_matches(NEW.data ->> 'content',
                              '\[\[([^]]+)\]\]', 'g')
               WITH ORDINALITY AS t(m, ord);
    ELSE
        NEW.wikilinks := ARRAY[]::text[];
    END IF;
    NEW.wikilinks_computed := true;
    RETURN NEW;
END;
$func$
"""

_BACKFILL_SQL = r"""
UPDATE pad_ws.pads p SET
    wikilinks = CASE
        WHEN p.pad_type = 'document'
         AND jsonb_typeof(p.data) = 'object'
         AND jsonb_typeof(p.data -> 'content') = 'string'
        THEN (SELECT coalesce(array_agg(m[1] ORDER BY ord),
                              ARRAY[]::text[])
                FROM regexp_matches(p.data ->> 'content',
                                    '\[\[([^]]+)\]\]', 'g')
                     WITH ORDINALITY AS t(m, ord))
        ELSE ARRAY[]::text[] END,
    wikilinks_computed = true
WHERE NOT p.wikilinks_computed
"""


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def _columns(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    if "pads" not in _tables(bind):
        return
    existing = _columns(bind, "pads")
    for name, type_, nullable, server_default in _COLUMNS:
        if name not in existing:
            op.add_column(
                "pads",
                sa.Column(
                    name, type_, nullable=nullable,
                    server_default=server_default,
                ),
                schema=SCHEMA,
            )
    op.execute(_FUNCTION_SQL)
    op.execute("DROP TRIGGER IF EXISTS pads_wikilinks_refresh ON pad_ws.pads")
    op.execute(
        "CREATE TRIGGER pads_wikilinks_refresh "
        "BEFORE INSERT OR UPDATE OF data, pad_type ON pad_ws.pads "
        "FOR EACH ROW EXECUTE FUNCTION pad_ws.pads_wikilinks_refresh()"
    )
    op.execute(_BACKFILL_SQL)


def downgrade() -> None:
    bind = op.get_bind()
    if "pads" not in _tables(bind):
        return
    op.execute("DROP TRIGGER IF EXISTS pads_wikilinks_refresh ON pad_ws.pads")
    op.execute("DROP FUNCTION IF EXISTS pad_ws.pads_wikilinks_refresh()")
    existing = _columns(bind, "pads")
    for name, _type, _nullable, _default in reversed(_COLUMNS):
        if name in existing:
            op.drop_column("pads", name, schema=SCHEMA)
