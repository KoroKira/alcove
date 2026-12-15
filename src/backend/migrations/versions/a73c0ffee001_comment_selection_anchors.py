"""comment text-selection anchors: quote, context, offsets (issue #73)"""
from alembic import op
import sqlalchemy as sa

revision = "a73c0ffee001"
down_revision = "63a1b2c3d4e5"
branch_labels = None
depends_on = None
SCHEMA = "pad_ws"

_COLUMNS = (
    ("anchor_quote", sa.Text()),
    ("anchor_prefix", sa.String(120)),
    ("anchor_suffix", sa.String(120)),
    ("anchor_start", sa.Integer()),
    ("anchor_end", sa.Integer()),
)


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "pad_comments" not in set(insp.get_table_names(schema=SCHEMA)):
        return
    existing = {c["name"] for c in insp.get_columns("pad_comments", schema=SCHEMA)}
    for name, type_ in _COLUMNS:
        if name not in existing:
            op.add_column("pad_comments", sa.Column(name, type_), schema=SCHEMA)


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "pad_comments" not in set(insp.get_table_names(schema=SCHEMA)):
        return
    existing = {c["name"] for c in insp.get_columns("pad_comments", schema=SCHEMA)}
    for name, _type in reversed(_COLUMNS):
        if name in existing:
            op.drop_column("pad_comments", name, schema=SCHEMA)
