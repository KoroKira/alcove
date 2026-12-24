"""Graph themes: GIN indexes on tags/content_terms (#343 tranche 3).

Revision ID: f94c0ffee017
Revises: f93c0ffee016

2026-12-24, Gitea #343 tranche 3. The themes-first graph level
aggregates the materialised tags/content_terms arrays in SQL and
loads one theme's pads on demand with an array-membership probe
(label = ANY(tags) / ANY(content_terms)). Without GIN that probe is
a whole-library scan (measured ~0.5 s at 100k synthetic pads for a
500-pad theme); with GIN it is a bitmap index probe. The overview
aggregation itself stays a bounded parallel scan of the two small
array columns (~0.15 s at 100k), never of pad content.

Additive only, built CONCURRENTLY, idempotent; fresh databases get
the indexes from ORM metadata (pad_model.__table_args__). Rollback
drops them; the graph keeps working, just slower at scale.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f94c0ffee017"
down_revision: Union[str, Sequence[str], None] = "f93c0ffee016"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"

_INDEXES = (
    ("ix_pads_tags_gin", "ON pad_ws.pads USING gin (tags)"),
    (
        "ix_pads_content_terms_gin",
        "ON pad_ws.pads USING gin (content_terms)",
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
