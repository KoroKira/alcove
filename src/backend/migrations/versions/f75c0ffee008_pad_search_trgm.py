"""Pad full-text search: pg_trgm indexes on search text and title.

Revision ID: f75c0ffee008
Revises: b275c0ffee007

2026-12-19 perf lot. Dashboard/MCP/RAG substring search used to load
every readable pad's `data` into Python (5,320 pads, 1.39 GB of text
on the real library, 6.9-8.5 s per query). The search now prefilters
in PostgreSQL and verifies candidates with the unchanged Python
matcher, so results are identical; these indexes make the prefilter
fast for rare/medium terms (fixture, same scale: 11 s scan -> 36 ms
rare term; dense terms take an ordered-scan path in the app).

Additive only: one extension + two indexes, no data touched, rollback
is DROP INDEX. Indexes build CONCURRENTLY (autocommit block, like the
pgvector HNSW migration) so writes keep flowing; on the real library
the data index build is minutes of CPU, so the deploy ritual
pre-builds it before the container swap and this migration then
no-ops via IF NOT EXISTS instead of blocking startup migrations.
Fresh databases get the indexes from the ORM metadata instead
(create_all + stamp head) and never replay this file.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "f75c0ffee008"
down_revision: Union[str, Sequence[str], None] = "b275c0ffee007"
branch_labels = None
depends_on = None

INDEXES = (
    (
        "ix_pads_content_lower_trgm",
        "(case when pad_type = 'document' "
        "then lower(coalesce(data ->> 'content', '')) "
        "else lower((data)::text) end) gin_trgm_ops",
    ),
    ("ix_pads_display_name_lower_trgm", "(lower(display_name)) gin_trgm_ops"),
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    # CONCURRENTLY cannot run inside a transaction; autocommit block
    # keeps writes flowing while the index builds over existing pads.
    with op.get_context().autocommit_block():
        for name, expression in INDEXES:
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} "
                f"ON pad_ws.pads USING gin ({expression})"
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, _expression in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS pad_ws.{name}")
    # pg_trgm itself is left installed: dropping an extension other
    # objects may rely on is never part of a rollback.
