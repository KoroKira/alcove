"""add notifications center tables (issue #74)"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "a74b1c2d3e4f"
down_revision = "d7e9a1c3f5b8"
branch_labels = None
depends_on = None
SCHEMA = "pad_ws"

TYPES = (
    "'pad_shared', 'pad_share_removed', 'agent_write', 'invitation_request', "
    "'invitation_accepted', 'mention', 'comment'"
)


def upgrade():
    # prepare-existing-db bootstraps ORM metadata first in CI; be idempotent.
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names(schema=SCHEMA))
    if "notifications" not in existing:
        op.create_table(
            "notifications",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column(
                "user_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("type", sa.String(40), nullable=False),
            sa.Column("actor_user_id", postgresql.UUID(as_uuid=True)),
            sa.Column("actor_type", sa.String(10), nullable=False, server_default="user"),
            sa.Column(
                "pad_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.pads.id", ondelete="SET NULL"),
            ),
            sa.Column("payload", postgresql.JSONB(), nullable=False, server_default="{}"),
            sa.Column("read_at", sa.DateTime(timezone=True)),
            sa.CheckConstraint(f"type IN ({TYPES})", name="ck_notifications_type"),
            sa.CheckConstraint(
                "actor_type IN ('user', 'agent', 'system')",
                name="ck_notifications_actor_type",
            ),
            schema=SCHEMA,
        )
        op.create_index(
            "ix_notifications_user_created", "notifications",
            ["user_id", "created_at"], schema=SCHEMA,
        )
        op.create_index(
            "ix_notifications_user_read", "notifications",
            ["user_id", "read_at"], schema=SCHEMA,
        )
    if "notification_preferences" not in existing:
        op.create_table(
            "notification_preferences",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column(
                "user_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("type", sa.String(40), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.UniqueConstraint("user_id", "type", name="uq_notification_prefs_user_type"),
            sa.CheckConstraint(f"type IN ({TYPES})", name="ck_notification_prefs_type"),
            schema=SCHEMA,
        )
        op.create_index(
            "ix_notification_prefs_user", "notification_preferences",
            ["user_id"], schema=SCHEMA,
        )


def downgrade():
    op.drop_table("notification_preferences", schema=SCHEMA)
    op.drop_table("notifications", schema=SCHEMA)
