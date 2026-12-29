"""Followed sources (#506): opt-in RSS/Atom feeds, deduplicated digest.

Revision ID: f506c0ffee506
Revises: f501c0ffee501

2026-12-29 followed-sources lot. Additive only:

- ``source_feeds``: one row per owner per followed feed URL. ``enabled``
  gates the periodic poller and manual "check now"; ``next_check_at``
  (indexed with ``enabled``) is the bounded due-queue the poller scans.
- ``source_entries``: feed items kept only long enough to dedupe and to
  show a bounded digest -- ``(source_id, guid)`` is unique so a feed
  re-serving the same item is skipped, never re-inserted; the
  ``(owner_id, created_at)`` / ``(source_id, created_at)`` indexes are
  what makes the global and per-source digest reads bounded instead of
  a scan over every entry. Deleting a source cascades to its entries
  (``ON DELETE CASCADE``) but never touches ``pads`` or the capture
  inbox -- #506 explicitly keeps those independent.
- ``pads``: one partial index (``owner_id, source_url`` where
  ``deleted_at IS NULL``) so the exact-URL dedupe check against the
  owner's existing pads (including capture-inbox pads, which are just
  pads) is an indexed point lookup, never a scan proportional to the
  library.

Rollback drops the new tables and the pads index; it never touches pad
rows.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f506c0ffee506"
down_revision: Union[str, Sequence[str], None] = "f501c0ffee501"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"
SOURCES_TABLE = "source_feeds"
ENTRIES_TABLE = "source_entries"
PADS_TABLE = "pads"
PADS_SOURCE_URL_INDEX = "ix_pads_owner_source_url"


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def upgrade() -> None:
    bind = op.get_bind()
    existing_tables = _tables(bind)

    if SOURCES_TABLE not in existing_tables:
        op.create_table(
            SOURCES_TABLE,
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column(
                "owner_id", postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("url", sa.Text(), nullable=False),
            sa.Column("label", sa.String(120), nullable=True),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("next_check_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_manual_check_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_check_ok", sa.Boolean(), nullable=True),
            sa.Column("last_check_error", sa.String(200), nullable=True),
            sa.Column("last_new_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_duplicate_count", sa.Integer(), nullable=False, server_default="0"),
            schema=SCHEMA,
        )
        op.create_index(
            "ix_source_feeds_owner_id", SOURCES_TABLE, ["owner_id"], schema=SCHEMA,
        )
        op.create_index(
            "ix_source_feeds_due", SOURCES_TABLE, ["enabled", "next_check_at"], schema=SCHEMA,
        )

    if ENTRIES_TABLE not in existing_tables:
        op.create_table(
            ENTRIES_TABLE,
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column(
                "source_id", postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.{SOURCES_TABLE}.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "owner_id", postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("guid", sa.String(600), nullable=False),
            sa.Column("canonical_url", sa.Text(), nullable=True),
            sa.Column("title", sa.String(300), nullable=False),
            sa.Column("summary", sa.String(600), nullable=True),
            sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="new"),
            sa.Column("duplicate_reason", sa.String(40), nullable=True),
            sa.Column("duplicate_pad_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("captured_pad_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.CheckConstraint(
                "status IN ('new', 'duplicate', 'captured')",
                name="ck_source_entries_status",
            ),
            sa.UniqueConstraint("source_id", "guid", name="uq_source_entries_source_guid"),
            schema=SCHEMA,
        )
        op.create_index(
            "ix_source_entries_owner_created", ENTRIES_TABLE, ["owner_id", "created_at"],
            schema=SCHEMA,
        )
        op.create_index(
            "ix_source_entries_source_created", ENTRIES_TABLE, ["source_id", "created_at"],
            schema=SCHEMA,
        )

    if PADS_TABLE in existing_tables:
        op.create_index(
            PADS_SOURCE_URL_INDEX, PADS_TABLE, ["owner_id", "source_url"],
            schema=SCHEMA,
            postgresql_where=sa.text("deleted_at IS NULL"),
            if_not_exists=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    existing_tables = _tables(bind)

    if PADS_TABLE in existing_tables:
        op.drop_index(
            PADS_SOURCE_URL_INDEX, table_name=PADS_TABLE, schema=SCHEMA, if_exists=True,
        )
    if ENTRIES_TABLE in existing_tables:
        op.drop_table(ENTRIES_TABLE, schema=SCHEMA)
    if SOURCES_TABLE in existing_tables:
        op.drop_table(SOURCES_TABLE, schema=SCHEMA)
