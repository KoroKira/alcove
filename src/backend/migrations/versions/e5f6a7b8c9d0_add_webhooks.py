"""add outbound webhooks + delivery log (issue #60)"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "e5f6a7b8c9d0"
down_revision = "a74b1c2d3e4f"
branch_labels = None
depends_on = None
SCHEMA = "pad_ws"


def upgrade():
    # prepare-existing-db bootstraps ORM metadata first in CI; be idempotent.
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names(schema=SCHEMA))
    if "webhooks" not in existing:
        op.create_table(
            "webhooks",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column(
                "owner_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("url", sa.Text(), nullable=False),
            sa.Column("secret", sa.String(128), nullable=False),
            sa.Column("events", postgresql.JSONB(), nullable=False, server_default="[]"),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_delivery_at", sa.DateTime(timezone=True)),
            sa.Column("last_status", sa.Integer()),
            schema=SCHEMA,
        )
        op.create_index("ix_webhooks_owner_id", "webhooks", ["owner_id"], schema=SCHEMA)
    if "webhook_deliveries" not in existing:
        op.create_table(
            "webhook_deliveries",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column(
                "webhook_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.webhooks.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("event", sa.String(40), nullable=False),
            sa.Column("pad_id", postgresql.UUID(as_uuid=True)),
            sa.Column("payload", postgresql.JSONB(), nullable=False),
            sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("response_status", sa.Integer()),
            sa.Column("error", sa.Text()),
            sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
            sa.Column("delivered_at", sa.DateTime(timezone=True)),
            schema=SCHEMA,
        )
        op.create_index(
            "ix_webhook_deliveries_webhook_created",
            "webhook_deliveries",
            ["webhook_id", "created_at"],
            schema=SCHEMA,
        )
        op.create_index(
            "ix_webhook_deliveries_due",
            "webhook_deliveries",
            ["status", "next_attempt_at"],
            schema=SCHEMA,
        )


def downgrade():
    op.drop_table("webhook_deliveries", schema=SCHEMA)
    op.drop_table("webhooks", schema=SCHEMA)
