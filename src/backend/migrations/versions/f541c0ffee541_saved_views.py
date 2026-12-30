"""Pinned saved views (#541): named, owner-scoped library filter presets.

Revision ID: f541c0ffee541
Revises: f506c0ffee506

Additive only: one new table, ``saved_views``. Each row stores an
allowlisted filter combination (see ``application.saved_views``) under
a name the owner picks -- never a pad id, never a query result.
Owner-scoped throughout (``ON DELETE CASCADE`` on the user), bounded
per owner (``application.saved_views.SAVED_VIEW_MAX_PER_OWNER``) and
ordered by a bounded ``position`` column.

Rollback drops the table; it never touches ``pads``, ``users`` or any
other table.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f541c0ffee541"
down_revision: Union[str, Sequence[str], None] = "f506c0ffee506"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"
TABLE = "saved_views"
INDEX = "ix_saved_views_owner_pinned"


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE in _tables(bind):
        return

    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column(
            "owner_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("filters", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint("position >= 0", name="ck_saved_views_position_bounded"),
        schema=SCHEMA,
    )
    op.create_index(
        INDEX, TABLE, ["owner_id", "pinned", "position"], schema=SCHEMA,
    )


def downgrade() -> None:
    bind = op.get_bind()
    existing_tables = _tables(bind)
    if TABLE in existing_tables:
        op.drop_index(INDEX, table_name=TABLE, schema=SCHEMA, if_exists=True)
        op.drop_table(TABLE, schema=SCHEMA)
