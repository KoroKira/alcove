"""Typed dependencies between pads and kanban cards (#542).

Revision ID: f542c0ffee542
Revises: f506c0ffee506

The unique key covers source lookups. The reverse index covers incoming
edges. Downgrading discards links only, leaving both pads untouched.
"""
from alembic import op
import sqlalchemy as sa

revision = "f542c0ffee542"
down_revision = "f506c0ffee506"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"
TABLE = "pad_relations"
INDEX = "ix_relations_target"


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(TABLE, schema=SCHEMA):
        op.create_table(
            TABLE,
            sa.Column("id", sa.UUID(), primary_key=True),
            sa.Column("source", sa.UUID(), sa.ForeignKey(
                f"{SCHEMA}.pads.id", ondelete="CASCADE"
            ), nullable=False),
            sa.Column("source_card", sa.String(128), nullable=False),
            sa.Column("target", sa.UUID(), sa.ForeignKey(
                f"{SCHEMA}.pads.id", ondelete="CASCADE"
            ), nullable=False),
            sa.Column("target_card", sa.String(128), nullable=False),
            sa.Column("kind", sa.String(10), nullable=False),
            sa.UniqueConstraint("source", "source_card", "target", "target_card", "kind"),
            sa.CheckConstraint("kind IN ('blocked_by', 'related')"),
            sa.CheckConstraint("source <> target OR source_card <> target_card"),
            schema=SCHEMA,
        )
    if INDEX not in {i["name"] for i in inspector.get_indexes(TABLE, schema=SCHEMA)}:
        op.create_index(INDEX, TABLE, ["target", "target_card"], schema=SCHEMA)


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE, schema=SCHEMA):
        op.drop_table(TABLE, schema=SCHEMA)
