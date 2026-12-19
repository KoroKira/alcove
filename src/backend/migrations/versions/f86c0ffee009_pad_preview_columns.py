"""Pad dashboard previews: materialized excerpt + cover columns.

Revision ID: f86c0ffee009
Revises: f75c0ffee008

2026-12-19 perf lot. The dashboard previews projection extracted
``data ->> 'content'`` and ran two image regexes over the full
content of every readable pad on every open: measured ~12.5 s SQL
cold on the real library (5,320 pads, 1.37 G characters; 3.4 s of
that is detoast alone, so bounding the regex to a content prefix
cannot fix it and would drop covers whose image sits deep in the
note). The excerpt and cover candidates are now materialized in
preview_* columns by a BEFORE INSERT / UPDATE OF data, pad_type
trigger applying the exact legacy expressions, so displayed
previews are identical, including deep images. Readers fall back
to the legacy extraction for rows with preview_computed=false.

Additive only: four columns, one function, one trigger; pad data
is never touched and rollback drops all three. Idempotent like the
previous lots: fresh databases bootstrap the columns + trigger
from ORM metadata (after_create DDL in pad_model.py) and stamp
head without replaying this file; the deploy ritual may also
pre-apply columns/trigger/backfill in batches before the
container swap, in which case the backfill below matches zero
rows and startup stays fast. On a database where neither happened,
the backfill is one UPDATE over uncomputed rows (~12 s at the
real library's scale).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f86c0ffee009"
down_revision: Union[str, Sequence[str], None] = "f75c0ffee008"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"

_COLUMNS = (
    ("preview_prefix", sa.Text(), True, None),
    ("preview_image_md", sa.Text(), True, None),
    ("preview_image_html", sa.Text(), True, None),
    ("preview_computed", sa.Boolean(), False, sa.text("false")),
)

# Frozen copy of the trigger SQL declared in
# database/models/pad_model.py (_PREVIEW_FUNCTION_SQL). The
# expressions must stay byte-identical to the legacy projection in
# application.pads.list_accessible_preview_rows.
_FUNCTION_SQL = r"""
CREATE OR REPLACE FUNCTION pad_ws.pads_preview_refresh() RETURNS trigger
LANGUAGE plpgsql AS $func$
DECLARE
    content text;
BEGIN
    IF NEW.pad_type = 'document' THEN
        content := coalesce(NEW.data ->> 'content', '');
        NEW.preview_prefix := left(ltrim(content, E' \t\n\r'), 1200);
        NEW.preview_image_md :=
            substring(content, '!\[[^\]]*\]\(\s*<?([^)>\s]+)');
        NEW.preview_image_html :=
            substring(content, '(?i)<img\y[^>]*\ysrc=["'']([^"'']+)');
    ELSE
        NEW.preview_prefix := '';
        NEW.preview_image_md := NULL;
        NEW.preview_image_html := NULL;
    END IF;
    NEW.preview_computed := true;
    RETURN NEW;
END;
$func$
"""

_BACKFILL_SQL = r"""
UPDATE pad_ws.pads p SET
    preview_prefix = CASE WHEN s.pad_type = 'document'
        THEN left(ltrim(s.c, E' \t\n\r'), 1200) ELSE '' END,
    preview_image_md = CASE WHEN s.pad_type = 'document'
        THEN substring(s.c, '!\[[^\]]*\]\(\s*<?([^)>\s]+)') ELSE NULL END,
    preview_image_html = CASE WHEN s.pad_type = 'document'
        THEN substring(s.c, '(?i)<img\y[^>]*\ysrc=["'']([^"'']+)')
        ELSE NULL END,
    preview_computed = true
FROM (SELECT id, pad_type, coalesce(data ->> 'content', '') AS c
      FROM pad_ws.pads WHERE NOT preview_computed) s
WHERE p.id = s.id AND NOT p.preview_computed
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
    op.execute("DROP TRIGGER IF EXISTS pads_preview_refresh ON pad_ws.pads")
    op.execute(
        "CREATE TRIGGER pads_preview_refresh "
        "BEFORE INSERT OR UPDATE OF data, pad_type ON pad_ws.pads "
        "FOR EACH ROW EXECUTE FUNCTION pad_ws.pads_preview_refresh()"
    )
    op.execute(_BACKFILL_SQL)


def downgrade() -> None:
    bind = op.get_bind()
    if "pads" not in _tables(bind):
        return
    op.execute("DROP TRIGGER IF EXISTS pads_preview_refresh ON pad_ws.pads")
    op.execute("DROP FUNCTION IF EXISTS pad_ws.pads_preview_refresh()")
    existing = _columns(bind, "pads")
    for name, _type, _nullable, _default in reversed(_COLUMNS):
        if name in existing:
            op.drop_column("pads", name, schema=SCHEMA)
