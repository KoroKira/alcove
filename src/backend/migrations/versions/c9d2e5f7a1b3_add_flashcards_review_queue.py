"""add persisted FSRS review queue (flashcards + review_events)

Issue #119: the FSRS queue lived only in browser localStorage. Cards
now persist per owner with pad provenance, dedupe key and full FSRS-5
state; review_events is the activity log behind the Review dashboard.

Revision ID: c9d2e5f7a1b3
Revises: c1a2b3d4e5f6
Create Date: 2026-12-15 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "c9d2e5f7a1b3"
down_revision: Union[str, None] = "c1a2b3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"


def upgrade() -> None:
    # Guarded for startup-migration replay on unstamped create_all databases
    # (see database/migration_runner.py); old-schema behaviour unchanged.
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names(schema="pad_ws"))
    if "flashcards" not in existing:
        op.create_table(
            "flashcards",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("pad_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("pad_title", sa.String(length=200), nullable=True),
            sa.Column("question", sa.Text(), nullable=False),
            sa.Column("answer", sa.Text(), nullable=False),
            sa.Column("source_excerpt", sa.Text(), nullable=True),
            sa.Column("source_timestamp_seconds", sa.Float(), nullable=True),
            sa.Column("origin", sa.String(length=20), nullable=False),
            sa.Column("dedupe_key", sa.String(length=64), nullable=False),
            sa.Column("due_day", sa.Integer(), nullable=False),
            sa.Column("stability", sa.Float(), nullable=False),
            sa.Column("difficulty", sa.Float(), nullable=False),
            sa.Column("reps", sa.Integer(), nullable=False),
            sa.Column("lapses", sa.Integer(), nullable=False),
            sa.Column("state", sa.String(length=20), nullable=False),
            sa.Column("last_review_day", sa.Integer(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.ForeignKeyConstraint(
                ["owner_id"], [f"{SCHEMA}.users.id"], ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["pad_id"], [f"{SCHEMA}.pads.id"], ondelete="SET NULL",
            ),
            sa.UniqueConstraint("owner_id", "dedupe_key", name="uq_flashcards_owner_dedupe"),
            schema=SCHEMA,
        )
        op.create_index("ix_flashcards_owner_due", "flashcards", ["owner_id", "due_day"], schema=SCHEMA)
        op.create_index("ix_flashcards_pad_id", "flashcards", ["pad_id"], schema=SCHEMA)
        op.create_index("ix_pad_ws_flashcards_id", "flashcards", ["id"], schema=SCHEMA)
        op.create_index("ix_pad_ws_flashcards_created_at", "flashcards", ["created_at"], schema=SCHEMA)
    if "review_events" not in existing:
        op.create_table(
            "review_events",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("card_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("day", sa.Integer(), nullable=False),
            sa.Column("rating", sa.Integer(), nullable=False),
            sa.Column("correct", sa.Boolean(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.ForeignKeyConstraint(
                ["owner_id"], [f"{SCHEMA}.users.id"], ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["card_id"], [f"{SCHEMA}.flashcards.id"], ondelete="CASCADE",
            ),
            schema=SCHEMA,
        )
        op.create_index("ix_review_events_owner_day", "review_events", ["owner_id", "day"], schema=SCHEMA)
        op.create_index("ix_pad_ws_review_events_id", "review_events", ["id"], schema=SCHEMA)
        op.create_index("ix_pad_ws_review_events_created_at", "review_events", ["created_at"], schema=SCHEMA)

def downgrade() -> None:
    op.drop_index("ix_review_events_owner_day", table_name="review_events", schema=SCHEMA)
    op.drop_index("ix_pad_ws_review_events_created_at", table_name="review_events", schema=SCHEMA)
    op.drop_index("ix_pad_ws_review_events_id", table_name="review_events", schema=SCHEMA)
    op.drop_table("review_events", schema=SCHEMA)
    op.drop_index("ix_flashcards_owner_due", table_name="flashcards", schema=SCHEMA)
    op.drop_index("ix_flashcards_pad_id", table_name="flashcards", schema=SCHEMA)
    op.drop_index("ix_pad_ws_flashcards_created_at", table_name="flashcards", schema=SCHEMA)
    op.drop_index("ix_pad_ws_flashcards_id", table_name="flashcards", schema=SCHEMA)
    op.drop_table("flashcards", schema=SCHEMA)
