"""guest comments through commenter share links (#63)

A commenter guest link must be able to comment without an account, so
``pad_comments.author_id`` becomes nullable and two columns record the
guest authorship: ``guest_name`` (display name typed by the guest) and
``share_link_id`` (the link that let them in, SET NULL if the link row
is ever deleted). A check constraint keeps exactly one authorship kind
per row. Existing rows are untouched: they all have an author and no
guest name, so they satisfy the new check as-is — zero data loss.

Downgrade deletes guest-authored comments (there is no user to
reassign them to) before restoring the NOT NULL author; member
comments are preserved.

Idempotent like the sharing migration: prepare-existing-db bootstraps
the ORM metadata first in CI, so the new columns may already exist.

Revision ID: 63a1b2c3d4e5
Revises: f3a9c1d2e4b5
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "63a1b2c3d4e5"
down_revision: Union[str, None] = "f3a9c1d2e4b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"
XOR_CHECK = (
    "(author_id IS NOT NULL AND guest_name IS NULL)"
    " OR (author_id IS NULL AND guest_name IS NOT NULL)"
)


def _columns(bind, table: str) -> dict:
    insp = sa.inspect(bind)
    return {c["name"]: c for c in insp.get_columns(table, schema=SCHEMA)}


def _checks(bind, table: str) -> set:
    insp = sa.inspect(bind)
    return {c["name"] for c in insp.get_check_constraints(table, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    columns = _columns(bind, "pad_comments")
    if "guest_name" not in columns:
        op.add_column(
            "pad_comments",
            sa.Column("guest_name", sa.String(80), nullable=True),
            schema=SCHEMA,
        )
    if "share_link_id" not in columns:
        op.add_column(
            "pad_comments",
            sa.Column(
                "share_link_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.share_links.id", ondelete="SET NULL"),
                nullable=True,
            ),
            schema=SCHEMA,
        )
    if not columns["author_id"]["nullable"]:
        op.alter_column(
            "pad_comments", "author_id",
            existing_type=postgresql.UUID(as_uuid=True),
            nullable=True,
            schema=SCHEMA,
        )
    if "ck_pad_comments_author_xor_guest" not in _checks(bind, "pad_comments"):
        op.create_check_constraint(
            "ck_pad_comments_author_xor_guest",
            "pad_comments",
            XOR_CHECK,
            schema=SCHEMA,
        )
    insp = sa.inspect(bind)
    indexes = {i["name"] for i in insp.get_indexes("pad_comments", schema=SCHEMA)}
    if "ix_pad_comments_share_link" not in indexes:
        op.create_index(
            "ix_pad_comments_share_link",
            "pad_comments",
            ["share_link_id"],
            schema=SCHEMA,
        )


def downgrade() -> None:
    bind = op.get_bind()
    columns = _columns(bind, "pad_comments")
    if "ck_pad_comments_author_xor_guest" in _checks(bind, "pad_comments"):
        op.drop_constraint(
            "ck_pad_comments_author_xor_guest",
            "pad_comments",
            type_="check",
            schema=SCHEMA,
        )
    insp = sa.inspect(bind)
    indexes = {i["name"] for i in insp.get_indexes("pad_comments", schema=SCHEMA)}
    if "ix_pad_comments_share_link" in indexes:
        op.drop_index(
            "ix_pad_comments_share_link", table_name="pad_comments", schema=SCHEMA
        )
    if "guest_name" in columns:
        # Guest comments have no account to reassign to; replies to them
        # cascade with the thread root.
        op.execute(
            f"DELETE FROM {SCHEMA}.pad_comments WHERE author_id IS NULL"
        )
        op.drop_column("pad_comments", "guest_name", schema=SCHEMA)
    if "share_link_id" in columns:
        op.drop_column("pad_comments", "share_link_id", schema=SCHEMA)
    if columns["author_id"]["nullable"]:
        op.alter_column(
            "pad_comments", "author_id",
            existing_type=postgresql.UUID(as_uuid=True),
            nullable=False,
            schema=SCHEMA,
        )
