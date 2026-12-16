"""multi-workspace lot 1: workspaces, members, default backfill (#62)

Revision ID: b62c0ffee001
Revises: a73c0ffee001

Zero-loss contract: creates ``workspaces`` + ``workspace_members``,
adds nullable ``users.active_workspace_id`` and ``pads.workspace_id``,
then backfills one default workspace per existing user (owner
membership, active selection, and that user's pads assigned to it).
No existing column is altered or dropped; downgrade removes only the
new layer (workspace assignments), never pads or users.

Idempotent like the notifications migration: CI bootstraps ORM
metadata before stamping, so tables/columns may already exist; the
backfill itself is guarded so re-running it creates nothing twice.
"""

from typing import Sequence, Union
from uuid import uuid4

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "b62c0ffee001"
down_revision: Union[str, None] = "a73c0ffee001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"
DEFAULT_NAME = "Personnel"


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def _columns(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    existing = _tables(bind)

    if "workspaces" not in existing:
        op.create_table(
            "workspaces",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("name", sa.String(80), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column(
                "owner_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.PrimaryKeyConstraint("id"),
            schema=SCHEMA,
        )
        op.create_index("ix_workspaces_owner_id", "workspaces", ["owner_id"], schema=SCHEMA)
        # BaseModel id/created_at carry index=True; mirror the ORM names
        # so `alembic check` sees no drift after a real downgrade/upgrade.
        op.create_index("ix_pad_ws_workspaces_id", "workspaces", ["id"], schema=SCHEMA)
        op.create_index("ix_pad_ws_workspaces_created_at", "workspaces", ["created_at"], schema=SCHEMA)
        op.create_index(
            "uq_workspaces_one_default_per_owner", "workspaces", ["owner_id"],
            unique=True, schema=SCHEMA,
            postgresql_where=sa.text("is_default"),
        )
    if "workspace_members" not in existing:
        op.create_table(
            "workspace_members",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column(
                "workspace_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.workspaces.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "user_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("role", sa.String(20), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("workspace_id", "user_id", name="uq_workspace_members_ws_user"),
            sa.CheckConstraint(
                "role IN ('owner', 'admin', 'editor', 'viewer')",
                name="ck_workspace_members_role",
            ),
            schema=SCHEMA,
        )
        op.create_index(
            "ix_workspace_members_workspace_id", "workspace_members",
            ["workspace_id"], schema=SCHEMA,
        )
        op.create_index(
            "ix_workspace_members_user_id", "workspace_members",
            ["user_id"], schema=SCHEMA,
        )
        op.create_index("ix_pad_ws_workspace_members_id", "workspace_members", ["id"], schema=SCHEMA)
        op.create_index(
            "ix_pad_ws_workspace_members_created_at", "workspace_members",
            ["created_at"], schema=SCHEMA,
        )
    if "active_workspace_id" not in _columns(bind, "users"):
        op.add_column(
            "users",
            sa.Column(
                "active_workspace_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.workspaces.id", ondelete="SET NULL"),
                nullable=True,
            ),
            schema=SCHEMA,
        )
    if "workspace_id" not in _columns(bind, "pads"):
        op.add_column(
            "pads",
            sa.Column(
                "workspace_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.workspaces.id", ondelete="SET NULL"),
                nullable=True,
            ),
            schema=SCHEMA,
        )
        op.create_index("ix_pads_workspace_id", "pads", ["workspace_id"], schema=SCHEMA)

    # Backfill: one default workspace per existing user who has none.
    user_ids = [row[0] for row in bind.execute(
        sa.text(
            f"""
            SELECT u.id FROM {SCHEMA}.users u
            WHERE NOT EXISTS (
                SELECT 1 FROM {SCHEMA}.workspaces w
                WHERE w.owner_id = u.id AND w.is_default
            )
            """
        )
    )]
    for user_id in user_ids:
        workspace_id = uuid4()
        bind.execute(
            sa.text(
                f"INSERT INTO {SCHEMA}.workspaces "
                "(id, name, owner_id, is_default) VALUES (:id, :name, :owner, true)"
            ),
            {"id": workspace_id, "name": DEFAULT_NAME, "owner": user_id},
        )
        bind.execute(
            sa.text(
                f"INSERT INTO {SCHEMA}.workspace_members "
                "(id, workspace_id, user_id, role) VALUES (:id, :ws, :user, 'owner') "
                "ON CONFLICT (workspace_id, user_id) DO NOTHING"
            ),
            {"id": uuid4(), "ws": workspace_id, "user": user_id},
        )
    # Active selection + legacy pads follow the default workspace.
    bind.execute(sa.text(
        f"""
        UPDATE {SCHEMA}.users u SET active_workspace_id = w.id
        FROM {SCHEMA}.workspaces w
        WHERE w.owner_id = u.id AND w.is_default
          AND u.active_workspace_id IS NULL
        """
    ))
    bind.execute(sa.text(
        f"""
        UPDATE {SCHEMA}.pads p SET workspace_id = w.id
        FROM {SCHEMA}.workspaces w
        WHERE w.owner_id = p.owner_id AND w.is_default
          AND p.workspace_id IS NULL
        """
    ))


def downgrade() -> None:
    # Removes only the #62 layer; pads/users and their data stay.
    bind = op.get_bind()
    existing = _tables(bind)
    if "pads" in existing and "workspace_id" in _columns(bind, "pads"):
        op.drop_index("ix_pads_workspace_id", table_name="pads", schema=SCHEMA)
        op.drop_column("pads", "workspace_id", schema=SCHEMA)
    if "users" in existing and "active_workspace_id" in _columns(bind, "users"):
        op.drop_column("users", "active_workspace_id", schema=SCHEMA)
    if "workspace_members" in existing:
        op.drop_table("workspace_members", schema=SCHEMA)
    if "workspaces" in existing:
        op.drop_table("workspaces", schema=SCHEMA)
