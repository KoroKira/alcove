"""fine-grained sharing: commenter/admin roles, folder grants, guest links (#63)

Backward compatible, with one deliberate relabel: since #73 landed,
existing ``viewer`` members may comment. The new matrix reserves
commenting to ``commenter`` and above (``viewer`` becomes true
read-only), so upgrade promotes every pre-existing viewer grant to
commenter: nobody loses the commenting they already had, and an owner
can downgrade a grant back to viewer to revoke it. Editor/owner rights
are unchanged, expires_at starts NULL (= no expiry) for every existing
grant, and the new tables start empty. Downgrade folds commenter back
to viewer, which under the pre-#63 code may comment again, so the
round trip preserves commenting too.

Idempotent like the webhooks migration: prepare-existing-db bootstraps
the ORM metadata first in CI, so folder_members/share_links may already
exist when this runs, while pad_members is dropped there and recreated
by e1a7b3c9d2f4 in its old shape.

Revision ID: f3a9c1d2e4b5
Revises: c73a1b2d3e4f
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f3a9c1d2e4b5"
down_revision: Union[str, None] = "c73a1b2d3e4f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"
NEW_ROLE_CHECK = "role IN ('owner', 'admin', 'editor', 'commenter', 'viewer')"
OLD_ROLE_CHECK = "role IN ('owner', 'editor', 'viewer')"


def _columns(bind, table: str) -> set:
    insp = sa.inspect(bind)
    return {column["name"] for column in insp.get_columns(table, schema=SCHEMA)}


def _tables(bind) -> set:
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    if "pad_members" in tables:
        # expires_at arriving now is the pre-#63 shape marker; on a
        # replay over a current schema it already exists and the
        # viewer promotion below must NOT run again (it would widen
        # deliberate read-only grants to commenter).
        pre_sharing_shape = "expires_at" not in _columns(bind, "pad_members")
        if pre_sharing_shape:
            op.add_column(
                "pad_members",
                sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
                schema=SCHEMA,
            )
        # Widen the role constraint. Existing rows all satisfy the new
        # check, so this cannot fail on data.
        op.execute(
            f"ALTER TABLE {SCHEMA}.pad_members"
            " DROP CONSTRAINT IF EXISTS ck_pad_members_role"
        )
        op.create_check_constraint(
            "ck_pad_members_role", "pad_members", NEW_ROLE_CHECK, schema=SCHEMA
        )
        # Pre-#63 viewers could comment (#73); promote them to commenter
        # so the new read-only viewer role does not revoke that right.
        # Every viewer row present now predates the commenter role (the
        # old constraint could not store it), so this cannot touch a
        # grant an owner deliberately set to read-only.
        if pre_sharing_shape:
            op.execute(
                f"UPDATE {SCHEMA}.pad_members SET role = 'commenter'"
                " WHERE role = 'viewer'"
            )

    if "folder_members" not in tables:
        op.create_table(
            "folder_members",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("folder", sa.String(length=80), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("role", sa.String(length=20), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
            sa.ForeignKeyConstraint(["owner_id"], [f"{SCHEMA}.users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], [f"{SCHEMA}.users.id"], ondelete="CASCADE"),
            sa.UniqueConstraint(
                "owner_id", "folder", "user_id",
                name="uq_folder_members_owner_folder_user",
            ),
            sa.CheckConstraint(
                "role IN ('viewer', 'commenter', 'editor', 'admin')",
                name="ck_folder_members_role",
            ),
            schema=SCHEMA,
        )
        op.create_index(
            "ix_folder_members_owner_folder", "folder_members",
            ["owner_id", "folder"], schema=SCHEMA,
        )
        op.create_index(
            "ix_folder_members_user_id", "folder_members", ["user_id"], schema=SCHEMA
        )
        op.create_index(
            "ix_pad_ws_folder_members_id", "folder_members", ["id"], schema=SCHEMA
        )
        op.create_index(
            "ix_pad_ws_folder_members_created_at", "folder_members",
            ["created_at"], schema=SCHEMA,
        )

    if "share_links" not in tables:
        op.create_table(
            "share_links",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("pad_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("folder", sa.String(length=80), nullable=True),
            sa.Column("token_hash", sa.String(length=64), nullable=False),
            sa.Column("role", sa.String(length=20), nullable=False, server_default="viewer"),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "created_by", postgresql.UUID(as_uuid=True), nullable=True
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.ForeignKeyConstraint(["owner_id"], [f"{SCHEMA}.users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["pad_id"], [f"{SCHEMA}.pads.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["created_by"], [f"{SCHEMA}.users.id"], ondelete="SET NULL"),
            sa.UniqueConstraint("token_hash", name="uq_share_links_token_hash"),
            sa.CheckConstraint(
                "role IN ('viewer', 'commenter')", name="ck_share_links_role"
            ),
            sa.CheckConstraint(
                "(pad_id IS NOT NULL AND folder IS NULL)"
                " OR (pad_id IS NULL AND folder IS NOT NULL)",
                name="ck_share_links_target",
            ),
            schema=SCHEMA,
        )
        op.create_index(
            "ix_share_links_pad_id", "share_links", ["pad_id"], schema=SCHEMA
        )
        op.create_index(
            "ix_share_links_owner_folder", "share_links",
            ["owner_id", "folder"], schema=SCHEMA,
        )
        op.create_index(
            "ix_pad_ws_share_links_id", "share_links", ["id"], schema=SCHEMA
        )
        op.create_index(
            "ix_pad_ws_share_links_created_at", "share_links",
            ["created_at"], schema=SCHEMA,
        )


def downgrade() -> None:
    # Folder grants and guest links have no pre-#63 representation and are
    # dropped. Pad grants in the new roles are folded to the closest old
    # role (admin -> editor, commenter -> viewer) so the old constraint
    # can be restored without deleting anyone's access outright; expiry is
    # dropped with the column. Roll back only with a backup, as with the
    # pad_members migration.
    bind = op.get_bind()
    tables = _tables(bind)
    if "share_links" in tables:
        op.drop_table("share_links", schema=SCHEMA)
    if "folder_members" in tables:
        op.drop_table("folder_members", schema=SCHEMA)
    if "pad_members" in tables:
        op.execute(
            f"UPDATE {SCHEMA}.pad_members SET role = 'editor' WHERE role = 'admin'"
        )
        op.execute(
            f"UPDATE {SCHEMA}.pad_members SET role = 'viewer' WHERE role = 'commenter'"
        )
        op.execute(
            f"ALTER TABLE {SCHEMA}.pad_members"
            " DROP CONSTRAINT IF EXISTS ck_pad_members_role"
        )
        op.create_check_constraint(
            "ck_pad_members_role", "pad_members", OLD_ROLE_CHECK, schema=SCHEMA
        )
        if "expires_at" in _columns(bind, "pad_members"):
            op.drop_column("pad_members", "expires_at", schema=SCHEMA)
