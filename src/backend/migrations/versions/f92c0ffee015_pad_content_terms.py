"""Pad content terms: materialized salient terms for graph concepts.

Revision ID: f92c0ffee015
Revises: f91c0ffee014

2026-12-20, Gitea #341. The graph atlas builds concept pills from
tags and title terms only; a subject that lives in pad bodies
("fromage" across the recipes) never appears. Scanning content at
graph-open time is forbidden (measured 2026-12-19: 5,320 pads,
~1.37 G content characters, ~6.4 s of detoast alone), so the top
candidate terms of each pad (services.content_terms, <= 16 folded
terms) are materialised in ``pads.content_terms`` by the debounced
indexing pass, and the graph aggregates those small arrays into
shared concepts (bounded: <= 18 concepts, <= 80 member ids each).
Every concept label literally occurs in its member pads; nothing is
named by an LLM or an embedding centroid.

Additive only: two columns, no trigger, pad data never touched.
Unlike the wikilinks/preview lots there is deliberately **no
backfill in this migration**: extracting terms detoasts every pad,
so the fill is a bounded, resumable job instead
(``content_terms_computed=false`` rows, 200 per app start, or
``scripts/backfill-content-terms.py`` in batches). Until a pad is
filled it simply contributes no content concept; tags/title
concepts and semantic edges are unchanged. Rollback drops both
columns; the graph endpoint then has no concepts to return and the
client falls back to tags/title concepts.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f92c0ffee015"
down_revision: Union[str, Sequence[str], None] = "f91c0ffee014"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"

_COLUMNS = (
    ("content_terms", postgresql.ARRAY(sa.Text()), True, None),
    ("content_terms_computed", sa.Boolean(), False, sa.text("false")),
)


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def _columns(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    if "pads" not in _tables(bind):
        return
    existing = _columns(bind, "pads")
    for name, type_, nullable, server_default in _COLUMNS:
        if name not in existing:
            op.add_column(
                "pads",
                sa.Column(
                    name, type_, nullable=nullable,
                    server_default=server_default,
                ),
                schema=SCHEMA,
            )


def downgrade() -> None:
    bind = op.get_bind()
    if "pads" not in _tables(bind):
        return
    existing = _columns(bind, "pads")
    for name, _type, _nullable, _default in reversed(_COLUMNS):
        if name in existing:
            op.drop_column("pads", name, schema=SCHEMA)
