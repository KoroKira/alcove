"""add pad comments with threads, mentions, resolution (issue #73)"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "c73a1b2d3e4f"
down_revision = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None
SCHEMA = "pad_ws"


def upgrade():
    # prepare-existing-db bootstraps ORM metadata first in CI; be idempotent.
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names(schema=SCHEMA))
    if "pad_comments" not in existing:
        op.create_table(
            "pad_comments",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column(
                "pad_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.pads.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "parent_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.pad_comments.id", ondelete="CASCADE"),
            ),
            sa.Column(
                "author_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("anchor_id", sa.String(200)),
            sa.Column("anchor_label", sa.String(200)),
            sa.Column(
                "mentioned_user_ids", postgresql.JSONB(),
                nullable=False, server_default="[]",
            ),
            sa.Column("resolved_at", sa.DateTime(timezone=True)),
            sa.Column(
                "resolved_by",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="SET NULL"),
            ),
            sa.Column("edited_at", sa.DateTime(timezone=True)),
            sa.Column("deleted_at", sa.DateTime(timezone=True)),
            sa.CheckConstraint(
                "parent_id IS NULL OR anchor_id IS NULL",
                name="ck_pad_comments_anchor_root_only",
            ),
            schema=SCHEMA,
        )
        op.create_index(
            "ix_pad_comments_pad_created", "pad_comments",
            ["pad_id", "created_at"], schema=SCHEMA,
        )
        op.create_index(
            "ix_pad_comments_pad_parent", "pad_comments",
            ["pad_id", "parent_id"], schema=SCHEMA,
        )
        op.create_index(
            "ix_pad_comments_author", "pad_comments", ["author_id"], schema=SCHEMA,
        )


def downgrade():
    op.drop_table("pad_comments", schema=SCHEMA)
