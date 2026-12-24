"""Graph pins: user-placed graph positions persist server-side (#343).

Revision ID: f93c0ffee016
Revises: f92c0ffee015

2026-12-24, Gitea #343 tranche 2. The graph layout stays deterministic
and client-side (tranche 1 cached the server concepts); what was lost
on every reload / device switch is the place the user gave a pad by
dragging it. ``graph_pins`` stores exactly that: one row per
(user, scope, pad) with two bounded coordinates, no pad content.

Additive only: one new table, FK ON DELETE CASCADE to users and pads
(account erasure and pad purge erase pins; soft-delete keeps them so
a trash restore keeps the place). Rollback drops the table; the graph
then simply falls back to the deterministic layout, nothing else
reads this table.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f93c0ffee016"
down_revision: Union[str, Sequence[str], None] = "f92c0ffee015"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"
TABLE = "graph_pins"


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE in _tables(bind):
        return
    op.create_table(
        TABLE,
        sa.Column(
            "user_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("scope_key", sa.String(36), primary_key=True),
        sa.Column(
            "pad_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.pads.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("x", sa.Float(), nullable=False),
        sa.Column("y", sa.Float(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "x >= -1000000 AND x <= 1000000",
            name="ck_graph_pins_x_bounded",
        ),
        sa.CheckConstraint(
            "y >= -1000000 AND y <= 1000000",
            name="ck_graph_pins_y_bounded",
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE in _tables(bind):
        op.drop_table(TABLE, schema=SCHEMA)
