"""Tag control: favorites, auto-tag rules, merge/move reports (#491).

Revision ID: f468c0ffee024
Revises: f467c0ffee023

2026-12-29 tag-control lot. Three additive, user-scoped tables:

- ``tag_favorites``: tags a user pinned to the top of their list.
- ``tag_rules``: explicit "if tag X / folder Y / source Z then add
  tag W" rules, matched only at pad creation -- never a silent
  background pass over the existing library.
- ``tag_merge_operations``: one row per source->target tag merge a
  user applied, with a bounded per-pad report so it can be undone
  as long as the pad's tags have not diverged since.

Additive only: three new tables, rollback drops them. Idempotent like
the other recent lots: a fresh database bootstraps the tables from
ORM metadata and stamps head without replaying this file; pre-applied
tables are detected and left alone.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f468c0ffee024"
down_revision: Union[str, Sequence[str], None] = "f467c0ffee023"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def upgrade() -> None:
    bind = op.get_bind()
    existing = _tables(bind)

    if "tag_favorites" not in existing:
        op.create_table(
            "tag_favorites",
            sa.Column(
                "user_id", postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("tag", sa.String(50), primary_key=True),
            sa.Column(
                "position", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "created_at", sa.DateTime(timezone=True),
                server_default=sa.func.now(),
            ),
            schema=SCHEMA,
        )

    if "tag_rules" not in existing:
        op.create_table(
            "tag_rules",
            sa.Column(
                "id", postgresql.UUID(as_uuid=True), primary_key=True,
            ),
            sa.Column(
                "owner_id", postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("match_type", sa.String(20), nullable=False),
            sa.Column("match_value", sa.String(80), nullable=False),
            sa.Column("add_tag", sa.String(50), nullable=False),
            sa.Column(
                "enabled", sa.Boolean(), nullable=False, server_default="true"
            ),
            sa.Column(
                "created_at", sa.DateTime(timezone=True),
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True),
                server_default=sa.func.now(),
            ),
            sa.CheckConstraint(
                "match_type IN ('tag', 'folder', 'source_type')",
                name="ck_tag_rules_match_type",
            ),
            schema=SCHEMA,
        )
        op.create_index(
            "ix_tag_rules_owner_id", "tag_rules", ["owner_id"], schema=SCHEMA,
        )

    if "tag_merge_operations" not in existing:
        op.create_table(
            "tag_merge_operations",
            sa.Column(
                "id", postgresql.UUID(as_uuid=True), primary_key=True,
            ),
            sa.Column(
                "owner_id", postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("source_tag", sa.String(50), nullable=False),
            sa.Column("target_tag", sa.String(50), nullable=False),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column(
                "applied_at", sa.DateTime(timezone=True),
                server_default=sa.func.now(), nullable=False,
            ),
            sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "total_matched", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "processed_count", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "applied_count", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "capped", sa.Boolean(), nullable=False, server_default="false"
            ),
            sa.Column(
                "items", postgresql.JSONB(), nullable=False,
                server_default="[]",
            ),
            schema=SCHEMA,
        )
        op.create_index(
            "ix_tag_merge_operations_owner_id", "tag_merge_operations",
            ["owner_id"], schema=SCHEMA,
        )


def downgrade() -> None:
    bind = op.get_bind()
    existing = _tables(bind)
    for table in ("tag_merge_operations", "tag_rules", "tag_favorites"):
        if table in existing:
            op.drop_table(table, schema=SCHEMA)
