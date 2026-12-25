"""Graph drill pins: positions inside a theme view persist (#343).

Revision ID: f96c0ffee019
Revises: f95c0ffee018

2026-12-25, Gitea #343. Dragging a pad in the whole-library graph
already pinned it server-side (f93c), but inside a theme drill-down
the drag only moved the pad for that view: the drill layout is
computed on the theme's pads only, so its coordinates are a separate
map and were simply thrown away on reload. Drill pins reuse the same
``graph_pins`` table with a longer scope key
(``"all|tag:<label>"``, ``"<workspace>|term:<label>"``); this
migration only widens ``scope_key`` from 36 to 160 chars so those
keys fit. No new table, no data moved, bounds unchanged in the
router (<= 2000 pins per user+scope, finite coordinates, pad must be
readable and carry the theme).

Rollback removes the drill-scope rows (the only ones that cannot fit
the old width -- exactly the feature being rolled back, like f95c
dropping its table) and narrows the column back; whole-library and
workspace pins are untouched either way.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f96c0ffee019"
down_revision: Union[str, Sequence[str], None] = "f95c0ffee018"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"
TABLE = "graph_pins"
OLD_LEN = 36
NEW_LEN = 160


def _scope_key_length(bind):
    for col in sa.inspect(bind).get_columns(TABLE, schema=SCHEMA):
        if col["name"] == "scope_key":
            return getattr(col["type"], "length", None)
    return None


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(sa.inspect(bind).get_table_names(schema=SCHEMA)):
        return
    length = _scope_key_length(bind)
    if length is not None and length >= NEW_LEN:
        return
    with op.batch_alter_table(TABLE, schema=SCHEMA) as batch:
        batch.alter_column(
            "scope_key",
            existing_type=sa.String(OLD_LEN),
            type_=sa.String(NEW_LEN),
            existing_nullable=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(sa.inspect(bind).get_table_names(schema=SCHEMA)):
        return
    length = _scope_key_length(bind)
    if length is not None and length <= OLD_LEN:
        return
    # Drill-scope keys are the only rows wider than the old column.
    bind.execute(sa.text(
        f"DELETE FROM {SCHEMA}.{TABLE} WHERE scope_key LIKE '%|%'"))
    with op.batch_alter_table(TABLE, schema=SCHEMA) as batch:
        batch.alter_column(
            "scope_key",
            existing_type=sa.String(NEW_LEN),
            type_=sa.String(OLD_LEN),
            existing_nullable=False,
        )
