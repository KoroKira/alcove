"""add invite-only onboarding tables"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision = "c1a2b3d4e5f6"
down_revision = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None
SCHEMA = "pad_ws"
def upgrade():
    # prepare-existing-db bootstraps ORM metadata first in CI; be idempotent.
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names(schema=SCHEMA))
    if "invitations" in existing and "invitation_requests" in existing:
        return
    op.create_table("invitations", sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()), sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()), sa.Column("email", sa.String(320), nullable=False), sa.Column("token_hash", sa.String(64), nullable=False, unique=True), sa.Column("created_by", postgresql.UUID(as_uuid=True)), sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False), sa.Column("accepted_at", sa.DateTime(timezone=True)), sa.Column("revoked_at", sa.DateTime(timezone=True)), sa.Column("keycloak_user_id", sa.String(64)), schema=SCHEMA)
    op.create_index("ix_invitations_email", "invitations", ["email"], schema=SCHEMA)
    op.create_index("ix_invitations_token_hash", "invitations", ["token_hash"], schema=SCHEMA)
    op.create_table("invitation_requests", sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()), sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()), sa.Column("email", sa.String(320), nullable=False), sa.Column("message", sa.Text(), nullable=False, server_default=""), sa.Column("status", sa.String(20), nullable=False, server_default="pending"), sa.Column("ip_hash", sa.String(64)), schema=SCHEMA)
    op.create_index("ix_invitation_requests_email", "invitation_requests", ["email"], schema=SCHEMA)
    op.create_index("ix_invitation_requests_status", "invitation_requests", ["status"], schema=SCHEMA)
def downgrade():
    op.drop_table("invitation_requests", schema=SCHEMA)
    op.drop_table("invitations", schema=SCHEMA)
