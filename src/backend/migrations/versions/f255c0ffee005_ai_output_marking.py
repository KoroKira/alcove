"""AI output marking + traceable human review (#255)

Revision ID: f255c0ffee005
Revises: e262c0ffee004

Additive and reversible:
- ``flashcards`` gains AI provenance (model / generated_at /
  generation_id, only for generated/quiz origins) and the human
  review trace (reviewed_by_id/name/at). All nullable: existing cards
  keep NULL = not recorded, never backfilled with invented facts.
- ``pads`` gains ``created_via`` ("agent" for MCP/API-token creation,
  "session" for a signed-in human). NULL = unknown for older pads.

Idempotent like the budget lot: CI bootstraps ORM metadata before
stamping, so columns may already exist.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f255c0ffee005"
down_revision: Union[str, None] = "e262c0ffee004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"

_FLASHCARD_COLUMNS = (
    ("ai_model", sa.String(200)),
    ("ai_generated_at", sa.DateTime(timezone=True)),
    ("ai_generation_id", sa.String(100)),
    ("reviewed_by_id", postgresql.UUID(as_uuid=True)),
    ("reviewed_by_name", sa.String(200)),
    ("reviewed_at", sa.DateTime(timezone=True)),
)
_PAD_COLUMNS = (("created_via", sa.String(20)),)
_FK_NAME = "fk_flashcards_reviewed_by_id_users"


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def _columns(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=SCHEMA)}


def _fks(bind, table):
    return {fk["name"] for fk in sa.inspect(bind).get_foreign_keys(table, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    for table, columns in (("flashcards", _FLASHCARD_COLUMNS), ("pads", _PAD_COLUMNS)):
        if table not in tables:
            continue
        existing = _columns(bind, table)
        for name, type_ in columns:
            if name not in existing:
                op.add_column(table, sa.Column(name, type_, nullable=True), schema=SCHEMA)
    if "flashcards" in tables and "users" in tables and _FK_NAME not in _fks(bind, "flashcards"):
        # ORM metadata bootstrap may have created the FK under its
        # auto-generated name; only add ours when no FK covers the column.
        covered = any(
            fk["constrained_columns"] == ["reviewed_by_id"]
            for fk in sa.inspect(bind).get_foreign_keys("flashcards", schema=SCHEMA)
        )
        if not covered:
            op.create_foreign_key(
                _FK_NAME, "flashcards", "users",
                ["reviewed_by_id"], ["id"],
                source_schema=SCHEMA, referent_schema=SCHEMA,
                ondelete="SET NULL",
            )


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    if "flashcards" in tables:
        for fk in sa.inspect(bind).get_foreign_keys("flashcards", schema=SCHEMA):
            if fk["constrained_columns"] == ["reviewed_by_id"] and fk["name"]:
                op.drop_constraint(fk["name"], "flashcards", schema=SCHEMA, type_="foreignkey")
        existing = _columns(bind, "flashcards")
        for name, _type in reversed(_FLASHCARD_COLUMNS):
            if name in existing:
                op.drop_column("flashcards", name, schema=SCHEMA)
    if "pads" in tables and "created_via" in _columns(bind, "pads"):
        op.drop_column("pads", "created_via", schema=SCHEMA)
