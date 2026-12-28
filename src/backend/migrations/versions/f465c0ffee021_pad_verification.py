"""Dated pad verification (#465)

Revision ID: f465c0ffee021
Revises: f98c0ffee021

Additive and reversible:
- ``pads`` gains the verification facts (verified_by_id/name/at,
  verification_expires_at, verified_version_id,
  verification_stale_at), all nullable: existing pads stay
  unverified, nothing is backfilled with invented attestations.
- Partial index ix_pads_verification_expiry for the
  verified/expired/needs-review search filter.
- Trigger pads_verification_stale: any ``data`` update after
  verification stamps verification_stale_at (status needs_review),
  on every write path (REST, MCP, canvas worker, API v1).

Idempotent like the earlier lots: CI bootstraps ORM metadata before
stamping, so columns/index/trigger may already exist. Downgrade
drops trigger, function, index and columns -- verification facts
are lost on downgrade, pad content and version snapshots are not.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f465c0ffee021"
down_revision: Union[str, None] = "f98c0ffee021"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "pad_ws"

_COLUMNS = (
    ("verified_by_id", postgresql.UUID(as_uuid=True)),
    ("verified_by_name", sa.String(200)),
    ("verified_at", sa.DateTime(timezone=True)),
    ("verification_expires_at", sa.DateTime(timezone=True)),
    ("verified_version_id", postgresql.UUID(as_uuid=True)),
    ("verification_stale_at", sa.DateTime(timezone=True)),
)
_FK_NAME = "fk_pads_verified_by_id_users"
_INDEX_NAME = "ix_pads_verification_expiry"

# Frozen copy of pad_model._VERIFICATION_STALE_FUNCTION_SQL.
_FUNCTION_SQL = r"""
CREATE OR REPLACE FUNCTION pad_ws.pads_verification_stale() RETURNS trigger
LANGUAGE plpgsql AS $func$
BEGIN
    IF OLD.verified_at IS NOT NULL
       AND NEW.data IS DISTINCT FROM OLD.data
       AND NEW.verified_at IS NOT DISTINCT FROM OLD.verified_at THEN
        NEW.verification_stale_at := now();
    END IF;
    RETURN NEW;
END;
$func$
"""


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def _columns(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    if "pads" not in _tables(bind):
        return
    existing = _columns(bind, "pads")
    for name, type_ in _COLUMNS:
        if name not in existing:
            op.add_column("pads", sa.Column(name, type_, nullable=True),
                          schema=SCHEMA)
    if "users" in _tables(bind):
        covered = any(
            fk["constrained_columns"] == ["verified_by_id"]
            for fk in sa.inspect(bind).get_foreign_keys("pads", schema=SCHEMA)
        )
        if not covered:
            op.create_foreign_key(
                _FK_NAME, "pads", "users", ["verified_by_id"], ["id"],
                source_schema=SCHEMA, referent_schema=SCHEMA,
                ondelete="SET NULL",
            )
    indexes = {i["name"] for i in sa.inspect(bind).get_indexes("pads", schema=SCHEMA)}
    if _INDEX_NAME not in indexes:
        op.create_index(
            _INDEX_NAME, "pads",
            ["verification_expires_at", "verified_at"],
            schema=SCHEMA,
            postgresql_where=sa.text("verified_at IS NOT NULL"),
        )
    if bind.dialect.name == "postgresql":
        op.execute(_FUNCTION_SQL)
        op.execute(
            "DROP TRIGGER IF EXISTS pads_verification_stale ON pad_ws.pads"
        )
        op.execute(
            "CREATE TRIGGER pads_verification_stale "
            "BEFORE UPDATE OF data ON pad_ws.pads "
            "FOR EACH ROW EXECUTE FUNCTION pad_ws.pads_verification_stale()"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if "pads" not in _tables(bind):
        return
    if bind.dialect.name == "postgresql":
        op.execute(
            "DROP TRIGGER IF EXISTS pads_verification_stale ON pad_ws.pads"
        )
        op.execute("DROP FUNCTION IF EXISTS pad_ws.pads_verification_stale()")
    indexes = {i["name"] for i in sa.inspect(bind).get_indexes("pads", schema=SCHEMA)}
    if _INDEX_NAME in indexes:
        op.drop_index(_INDEX_NAME, table_name="pads", schema=SCHEMA)
    for fk in sa.inspect(bind).get_foreign_keys("pads", schema=SCHEMA):
        if fk["constrained_columns"] == ["verified_by_id"] and fk["name"]:
            op.drop_constraint(fk["name"], "pads", schema=SCHEMA,
                               type_="foreignkey")
    existing = _columns(bind, "pads")
    for name, _type in reversed(_COLUMNS):
        if name in existing:
            op.drop_column("pads", name, schema=SCHEMA)
