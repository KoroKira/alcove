"""Per-folder concept-graph opt-in + concept hides (#498).

Revision ID: f471c0ffee027
Revises: f470c0ffee026

2026-12-29, Gitea #498. The library-wide content concepts (#341/#343)
get a per-folder opt-in gate: ``folder_concept_settings`` is one row
per (owner, folder), missing = disabled, exactly like the folder
grants in ``folder_members`` (#63) and the unrelated-but-same-shape
``graph_theme_pins`` (#343). ``graph_concept_hides`` is the "hide this
concept" gesture, one row per (owner, folder, label).

Additive only: two new tables, both FK ON DELETE CASCADE to users
only (a folder is a name, not a row -- see ``application.trash_folders``,
which now also moves/drops these rows on folder rename/delete).
Rollback drops both tables; nothing else reads them, so the folder
concept layer simply stops existing, the rest of the graph is
unaffected.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f471c0ffee027"
down_revision: Union[str, Sequence[str], None] = "f470c0ffee026"
branch_labels = None
depends_on = None

SCHEMA = "pad_ws"
SETTINGS_TABLE = "folder_concept_settings"
HIDES_TABLE = "graph_concept_hides"


def _tables(bind):
    return set(sa.inspect(bind).get_table_names(schema=SCHEMA))


def upgrade() -> None:
    bind = op.get_bind()
    existing = _tables(bind)
    if SETTINGS_TABLE not in existing:
        op.create_table(
            SETTINGS_TABLE,
            sa.Column(
                "owner_id", postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("folder", sa.String(80), primary_key=True),
            sa.Column(
                "enabled", sa.Boolean(), nullable=False,
                server_default=sa.false(),
            ),
            sa.Column(
                "created_at", sa.DateTime(timezone=True),
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True),
                server_default=sa.func.now(),
            ),
            schema=SCHEMA,
        )
    if HIDES_TABLE not in existing:
        op.create_table(
            HIDES_TABLE,
            sa.Column(
                "owner_id", postgresql.UUID(as_uuid=True),
                sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("folder", sa.String(80), primary_key=True),
            sa.Column("label", sa.String(80), primary_key=True),
            sa.Column(
                "created_at", sa.DateTime(timezone=True),
                server_default=sa.func.now(),
            ),
            schema=SCHEMA,
        )
        op.create_index(
            "ix_graph_concept_hides_owner_folder",
            HIDES_TABLE, ["owner_id", "folder"], schema=SCHEMA,
        )


def downgrade() -> None:
    bind = op.get_bind()
    existing = _tables(bind)
    if HIDES_TABLE in existing:
        op.drop_table(HIDES_TABLE, schema=SCHEMA)
    if SETTINGS_TABLE in existing:
        op.drop_table(SETTINGS_TABLE, schema=SCHEMA)
