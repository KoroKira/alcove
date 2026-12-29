"""Multi-format quiz generation (#496)

Revision ID: f470c0ffee026
Revises: f469c0ffee025

Additive: ``flashcards`` gains ``format`` (open/qcm/cloze/matching,
defaulting to "open" so every existing card -- all of them plain
question/answer today -- keeps its current rendering) and
``format_data`` (the format's structured payload: QCM options,
cloze blank, or matching pairs; NULL for "open", which needs none).
No new table: generation stays a draft held client-side until the
user validates it, exactly like the existing extract/generate flow
(#119) -- only validated cards ever reach this table, so FSRS itself
is untouched.

Idempotent like the neighbouring f4xx lots: a fresh database
bootstraps the column from ORM metadata and stamps head without
replaying this file; a pre-applied column is detected and left alone.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f470c0ffee026"
down_revision: Union[str, None] = "f469c0ffee025"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"
TABLE = "flashcards"


def _columns(bind):
    return {c["name"] for c in sa.inspect(bind).get_columns(TABLE, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(sa.inspect(bind).get_table_names(schema=SCHEMA)):
        return
    existing = _columns(bind)
    if "format" not in existing:
        op.add_column(
            TABLE,
            sa.Column("format", sa.String(20), nullable=False, server_default="open"),
            schema=SCHEMA,
        )
    if "format_data" not in existing:
        op.add_column(
            TABLE,
            sa.Column(
                "format_data",
                postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite"),
                nullable=True,
            ),
            schema=SCHEMA,
        )


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(sa.inspect(bind).get_table_names(schema=SCHEMA)):
        return
    existing = _columns(bind)
    if "format_data" in existing:
        op.drop_column(TABLE, "format_data", schema=SCHEMA)
    if "format" in existing:
        op.drop_column(TABLE, "format", schema=SCHEMA)
