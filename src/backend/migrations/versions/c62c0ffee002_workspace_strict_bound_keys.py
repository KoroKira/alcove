"""workspace strict lot: bound credentials + pad home backfill (#62)

Revision ID: c62c0ffee002
Revises: b62c0ffee001

Decision (Guilhem, 2026-12-16): one pad = one workspace, strict.

Additive and reversible:
- adds nullable ``workspace_id`` to ``mcp_api_keys`` and
  ``api_tokens`` (NULL = legacy unbound credential, behaviour
  unchanged; set = confined to that single workspace);
- backfills one default workspace per user who has none, points
  ``users.active_workspace_id`` at it when NULL, and assigns every
  pad with no home to its owner's default workspace.

No column is altered or dropped, no pad/user/key row is deleted.
``pads.workspace_id`` stays nullable on purpose: the application
layer assigns exactly one home on every creation/move, and keeping
the column nullable makes this migration (and its downgrade, which
only drops the two new credential columns) safe to roll back.
Pad assignments made by the backfill are data, not schema: the
downgrade deliberately leaves them in place (zero loss).

Idempotent like lot 1: CI bootstraps ORM metadata before stamping,
so columns/indexes may already exist; the backfill is guarded so
re-running it creates nothing twice.
"""

from typing import Sequence, Union
from uuid import uuid4

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "c62c0ffee002"
down_revision: Union[str, None] = "b62c0ffee001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"
DEFAULT_NAME = "Personnel"


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def _columns(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=SCHEMA)}


def _indexes(bind, table):
    return {i["name"] for i in sa.inspect(bind).get_indexes(table, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    for table, index in (
        ("mcp_api_keys", "ix_mcp_api_keys_workspace_id"),
        ("api_tokens", "ix_api_tokens_workspace_id"),
    ):
        if table not in tables:
            continue
        if "workspace_id" not in _columns(bind, table):
            op.add_column(
                table,
                sa.Column(
                    "workspace_id",
                    postgresql.UUID(as_uuid=True),
                    sa.ForeignKey(f"{SCHEMA}.workspaces.id", ondelete="SET NULL"),
                    nullable=True,
                ),
                schema=SCHEMA,
            )
        if index not in _indexes(bind, table):
            op.create_index(index, table, ["workspace_id"], schema=SCHEMA)

    # Backfill: one default workspace per existing user who has none
    # (same guarded shape as lot 1, so users created since then and
    # pads created before the strict lot all get exactly one home).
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
    # Removes only the credential binding columns. Workspace
    # assignments on pads/users are data and stay (zero loss); the
    # lot 1 downgrade remains the way to drop the whole layer.
    bind = op.get_bind()
    tables = _tables(bind)
    for table, index in (
        ("mcp_api_keys", "ix_mcp_api_keys_workspace_id"),
        ("api_tokens", "ix_api_tokens_workspace_id"),
    ):
        if table not in tables:
            continue
        if index in _indexes(bind, table):
            op.drop_index(index, table_name=table, schema=SCHEMA)
        if "workspace_id" in _columns(bind, table):
            op.drop_column(table, "workspace_id", schema=SCHEMA)
