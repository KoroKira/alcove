"""Graph theme pins: pinned themes keep their place (#343).

Revision ID: f95c0ffee018
Revises: f94c0ffee017

2026-12-25, Gitea #343. The themes-first graph level ranks themes by
score, so a theme the user cares about moves (or falls out of the
top 48) as the library grows. ``graph_theme_pins`` stores exactly
the user's choice: one row per (user, scope, kind, label) with its
pin-order position, no pad content. Bounded in the router: at most
24 pins per user and scope, label at most 80 chars, pinning requires
at least 3 readable pads carrying the theme in that scope.

Additive only: one new table, FK ON DELETE CASCADE to users (account
erasure erases theme pins; a theme is a tag/term, not a row, so
there is no pad FK -- a faded theme keeps its pin and is reported
unavailable). Rollback drops the table; the themes panel then simply
falls back to score order, nothing else reads this table.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f95c0ffee018"
down_revision: Union[str, Sequence[str], None] = "f94c0ffee017"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"
TABLE = "graph_theme_pins"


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
        sa.Column("kind", sa.String(4), primary_key=True),
        sa.Column("label", sa.String(80), primary_key=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "kind IN ('tag', 'term')",
            name="ck_graph_theme_pins_kind",
        ),
        sa.CheckConstraint(
            "position >= 0",
            name="ck_graph_theme_pins_position_bounded",
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE in _tables(bind):
        op.drop_table(TABLE, schema=SCHEMA)
