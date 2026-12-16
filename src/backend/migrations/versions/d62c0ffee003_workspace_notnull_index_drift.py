"""pads.workspace_id NOT NULL + BaseModel index drift (#62 follow-up)

Revision ID: d62c0ffee003
Revises: c62c0ffee002

Two leftovers from the workspace-strict lot and the ``alembic check``
run that followed its prod deploy (2026-12-16):

1. ``pads.workspace_id`` becomes NOT NULL. c62 kept it nullable for a
   safe first rollout; prod/demo then showed 0 NULL out of 5 324 / 6
   pads and every creation path assigns exactly one home, so the
   column now enforces the strict one-pad-one-workspace rule in the
   schema itself. Upgrade first re-runs the defensive backfill
   (default "Personnel" workspace per owner, member row, active
   fallback, NULL pads re-homed) and *refuses* — rolling the whole
   migration back — if any NULL survives, rather than deleting or
   guessing. The foreign key moves from ON DELETE SET NULL (which
   would violate NOT NULL) to ON DELETE RESTRICT: deleting a
   workspace that still homes pads is now impossible at the schema
   level too; the endpoint already re-homes every pad to its owner's
   default before deleting.

2. Index drift: ``BaseModel.id`` / ``created_at`` carry
   ``index=True``, so the ORM metadata expects
   ``ix_pad_ws_<table>_id`` / ``ix_pad_ws_<table>_created_at`` on
   every table. The migrations that created invitations,
   invitation_requests, notifications, notification_preferences,
   webhooks, webhook_deliveries and pad_comments forgot them, so
   ``alembic check`` reported drift on databases built by migration
   (prod/demo) while create_all databases (fresh/CI) already had
   them. This migration creates exactly the missing ones, guarded by
   inspect, so both shapes converge. They duplicate the PK index for
   ``id`` — wasteful but consistent with every other table; removing
   ``index=True`` globally is a separate, larger cleanup.

Downgrade restores nullable + ON DELETE SET NULL and drops the drift
indexes. Backfilled assignments are data and stay (zero loss), same
contract as b62/c62.
"""

from typing import Sequence, Union
from uuid import uuid4

from alembic import op
import sqlalchemy as sa

revision: str = "d62c0ffee003"
down_revision: Union[str, None] = "c62c0ffee002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"
DEFAULT_NAME = "Personnel"

# Tables whose creating migration omitted the BaseModel indexes.
DRIFT_TABLES = (
    "invitations",
    "invitation_requests",
    "notifications",
    "notification_preferences",
    "webhooks",
    "webhook_deliveries",
    "pad_comments",
)


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def _indexes(bind, table):
    return {i["name"] for i in sa.inspect(bind).get_indexes(table, schema=SCHEMA)}


def _backfill(bind) -> None:
    # One default workspace per user who has none (guarded, idempotent,
    # same shape as b62/c62).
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
    # Repair a default workspace whose owner membership row is missing
    # (the pad would be homed somewhere its owner cannot open).
    bind.execute(sa.text(
        f"""
        INSERT INTO {SCHEMA}.workspace_members (id, workspace_id, user_id, role)
        SELECT gen_random_uuid(), w.id, w.owner_id, 'owner'
        FROM {SCHEMA}.workspaces w
        WHERE w.is_default AND w.owner_id IS NOT NULL
        ON CONFLICT (workspace_id, user_id) DO NOTHING
        """
    ))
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


def _workspace_fk(bind):
    """The pads.workspace_id -> workspaces.id FK, or None."""
    for fk in sa.inspect(bind).get_foreign_keys("pads", schema=SCHEMA):
        if fk["referred_table"] == "workspaces" and fk["constrained_columns"] == ["workspace_id"]:
            return fk
    return None


def _set_fk_ondelete(bind, ondelete: str) -> None:
    fk = _workspace_fk(bind)
    if fk is None:
        raise RuntimeError(
            "pads.workspace_id foreign key to workspaces not found; "
            "refusing to guess the schema shape"
        )
    current = (fk.get("options") or {}).get("ondelete")
    if current == ondelete:
        return
    name = fk["name"] or "pads_workspace_id_fkey"
    op.drop_constraint(name, "pads", schema=SCHEMA, type_="foreignkey")
    op.create_foreign_key(
        name, "pads", "workspaces",
        ["workspace_id"], ["id"],
        source_schema=SCHEMA, referent_schema=SCHEMA,
        ondelete=ondelete,
    )


def _pads_workspace_nullable(bind) -> bool:
    for col in sa.inspect(bind).get_columns("pads", schema=SCHEMA):
        if col["name"] == "workspace_id":
            return bool(col["nullable"])
    raise RuntimeError("pads.workspace_id column not found")


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    _backfill(bind)

    remaining = bind.execute(sa.text(
        f"SELECT count(*) FROM {SCHEMA}.pads WHERE workspace_id IS NULL"
    )).scalar_one()
    if remaining:
        raise RuntimeError(
            f"{remaining} pad(s) still have workspace_id NULL after the "
            "defensive backfill (owner without a default workspace?); "
            "refusing NOT NULL instead of deleting or guessing — "
            "migration rolled back, no data changed"
        )

    _set_fk_ondelete(bind, "RESTRICT")
    if _pads_workspace_nullable(bind):
        op.alter_column(
            "pads", "workspace_id",
            existing_type=sa.UUID(as_uuid=True),
            nullable=False,
            schema=SCHEMA,
        )

    for table in DRIFT_TABLES:
        if table not in tables:
            continue
        existing = _indexes(bind, table)
        for column in ("id", "created_at"):
            index = f"ix_{SCHEMA}_{table}_{column}"
            if index not in existing:
                op.create_index(index, table, [column], schema=SCHEMA)


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    for table in DRIFT_TABLES:
        if table not in tables:
            continue
        existing = _indexes(bind, table)
        for column in ("id", "created_at"):
            index = f"ix_{SCHEMA}_{table}_{column}"
            if index in existing:
                op.drop_index(index, table_name=table, schema=SCHEMA)

    if not _pads_workspace_nullable(bind):
        op.alter_column(
            "pads", "workspace_id",
            existing_type=sa.UUID(as_uuid=True),
            nullable=True,
            schema=SCHEMA,
        )
    _set_fk_ondelete(bind, "SET NULL")
    # Backfilled workspace assignments stay: data, not schema.
