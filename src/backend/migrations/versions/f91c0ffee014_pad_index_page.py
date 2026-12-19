"""Pad index pages: composite indexes for keyset listing.

Revision ID: f91c0ffee014
Revises: f90c0ffee013

2026-12-19 scale lot. GET /api/pad/index pages pad metadata by
(updated_at DESC, id DESC) with owner/folder filters, replacing
the whole-library /users/me transfer (53.6 MB / 6 s measured on a
synthetic 100k-pad library). Two partial composite indexes make
each page an index probe instead of a scan+sort whose cost grows
with the library:

- (owner_id, updated_at DESC, id DESC) WHERE deleted_at IS NULL
- (owner_id, folder, updated_at DESC, id DESC) WHERE deleted_at IS NULL

Additive only, built CONCURRENTLY, idempotent; fresh databases get
them from ORM metadata (pad_model.__table_args__).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f91c0ffee014"
down_revision: Union[str, Sequence[str], None] = "f90c0ffee013"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"

_INDEXES = (
    (
        "ix_pads_owner_updated_id",
        "ON pad_ws.pads (owner_id, updated_at DESC, id DESC) "
        "WHERE deleted_at IS NULL",
    ),
    (
        "ix_pads_sharing_updated_id",
        "ON pad_ws.pads (sharing_policy, updated_at DESC, id DESC) "
        "WHERE deleted_at IS NULL",
    ),
    (
        "ix_pads_owner_folder_updated_id",
        "ON pad_ws.pads (owner_id, folder, updated_at DESC, id DESC) "
        "WHERE deleted_at IS NULL",
    ),
)


def upgrade() -> None:
    bind = op.get_bind()
    if "pads" not in set(sa.inspect(bind).get_table_names(schema=SCHEMA)):
        return
    with op.get_context().autocommit_block():
        for name, definition in _INDEXES:
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} {definition}"
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, _ in _INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS pad_ws.{name}")
