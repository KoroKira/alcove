"""agent journal: mcp key attribution + tamper-evident hash chain (#261)

Revision ID: a261c0ffee006
Revises: a4c6d8e0f2b4, d4e6b19f2a71, f255c0ffee005

Additive and reversible; also merges the three open heads so the graph
has a single head again. Adds to ``audit_events``:
- ``mcp_api_key_id`` (FK SET NULL + index): which MCP key acted. Until
  now only API tokens were attributable, so MCP tool calls could not be
  journaled per key;
- ``prev_hash`` / ``event_hash`` (nullable): per-owner SHA-256 hash
  chain over journal events (tamper-evidence, see
  application/agent_journal.py). Existing rows stay NULL (unchained).

Idempotent like the other lots: CI bootstraps ORM metadata before
stamping, so columns/constraints may already exist.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "a261c0ffee006"
down_revision: Union[str, Sequence[str], None] = (
    "a4c6d8e0f2b4", "d4e6b19f2a71", "a264c0ffee006",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"
TABLE = "audit_events"
FK_NAME = "fk_audit_events_mcp_api_key_id"
INDEX_NAME = "ix_audit_events_mcp_api_key_id"


def _columns(bind):
    return {c["name"] for c in sa.inspect(bind).get_columns(TABLE, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(sa.inspect(bind).get_table_names(schema=SCHEMA)):
        return
    existing = _columns(bind)
    if "mcp_api_key_id" not in existing:
        op.add_column(
            TABLE,
            sa.Column("mcp_api_key_id", postgresql.UUID(as_uuid=True), nullable=True),
            schema=SCHEMA,
        )
    for name in ("prev_hash", "event_hash"):
        if name not in existing:
            op.add_column(
                TABLE, sa.Column(name, sa.String(64), nullable=True), schema=SCHEMA)
    fks = {fk["name"] for fk in sa.inspect(bind).get_foreign_keys(TABLE, schema=SCHEMA)}
    if FK_NAME not in fks and not any(
        fk.get("referred_table") == "mcp_api_keys"
        for fk in sa.inspect(bind).get_foreign_keys(TABLE, schema=SCHEMA)
    ):
        op.create_foreign_key(
            FK_NAME, TABLE, "mcp_api_keys",
            ["mcp_api_key_id"], ["id"],
            source_schema=SCHEMA, referent_schema=SCHEMA, ondelete="SET NULL",
        )
    indexes = {ix["name"] for ix in sa.inspect(bind).get_indexes(TABLE, schema=SCHEMA)}
    if INDEX_NAME not in indexes:
        op.create_index(INDEX_NAME, TABLE, ["mcp_api_key_id"], schema=SCHEMA)


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(sa.inspect(bind).get_table_names(schema=SCHEMA)):
        return
    indexes = {ix["name"] for ix in sa.inspect(bind).get_indexes(TABLE, schema=SCHEMA)}
    if INDEX_NAME in indexes:
        op.drop_index(INDEX_NAME, table_name=TABLE, schema=SCHEMA)
    for fk in sa.inspect(bind).get_foreign_keys(TABLE, schema=SCHEMA):
        if fk.get("referred_table") == "mcp_api_keys" and fk.get("name"):
            op.drop_constraint(fk["name"], TABLE, schema=SCHEMA, type_="foreignkey")
    existing = _columns(bind)
    for name in ("event_hash", "prev_hash", "mcp_api_key_id"):
        if name in existing:
            op.drop_column(TABLE, name, schema=SCHEMA)
