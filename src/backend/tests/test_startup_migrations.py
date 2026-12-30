"""Startup migrations + workspace NOT NULL contract (#62 follow-up).

Unit layer (always runs): env opt-out parsing, model metadata
(NOT NULL + ON DELETE RESTRICT), migration chain shape, drift-index
list matching the ORM metadata.

Integration layer (real PostgreSQL): the before_insert home guard and
a startup-migration run against an already-current database.
"""

from pathlib import Path
from uuid import uuid4

import pytest

from database.migration_runner import migrations_enabled
from database.models import Base, PadStore

BACKEND = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "raw,expected",
    [
        (None, True),
        ("", True),
        ("true", True),
        ("TRUE", True),
        ("1", True),
        ("yes", True),
        ("on", True),
        ("false", False),
        ("0", False),
        ("no", False),
        ("off", False),
    ],
)
def test_migrations_enabled_parsing(raw, expected):
    env = {} if raw is None else {"ALCOVE_RUN_MIGRATIONS": raw}
    assert migrations_enabled(env) is expected


def test_migrations_enabled_rejects_garbage():
    with pytest.raises(RuntimeError, match="ALCOVE_RUN_MIGRATIONS"):
        migrations_enabled({"ALCOVE_RUN_MIGRATIONS": "maybe"})


def test_pad_workspace_column_is_not_null_restrict():
    column = PadStore.__table__.c.workspace_id
    assert column.nullable is False
    fks = list(column.foreign_keys)
    assert len(fks) == 1
    assert fks[0].ondelete == "RESTRICT"


def test_d62_migration_chains_on_c62_and_covers_drift_tables():
    path = BACKEND / "migrations" / "versions" / (
        "d62c0ffee003_workspace_notnull_index_drift.py"
    )
    source = path.read_text()
    assert 'revision: str = "d62c0ffee003"' in source
    assert 'down_revision: Union[str, None] = "c62c0ffee002"' in source
    # Every drift table really carries the BaseModel indexes in the
    # ORM metadata, so creating them in the migration converges
    # migrated and create_all databases (alembic check clean).
    for table in (
        "invitations",
        "invitation_requests",
        "notifications",
        "notification_preferences",
        "webhooks",
        "webhook_deliveries",
        "pad_comments",
    ):
        assert f'"{table}"' in source
        metadata_table = Base.metadata.tables[f"pad_ws.{table}"]
        index_names = {i.name for i in metadata_table.indexes}
        assert f"ix_pad_ws_{table}_id" in index_names
        assert f"ix_pad_ws_{table}_created_at" in index_names


def test_single_migration_head_is_f541c():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "migrations"))
    script = ScriptDirectory.from_config(config)
    assert script.get_heads() == ["f541c0ffee541"]  # P2: quiz f470 -> concepts f471 -> compilations f472 -> inbox f501 -> sources f506 -> relations f542 -> saved views f541, chainees sur f469c


@pytest.mark.integration
async def test_startup_migrations_current_and_insert_guard(integration_session):
    from database.database import engine
    from database.migration_runner import run_startup_migrations
    from database.models import UserStore

    # #434: Alembic runs in the API process; its env.py fileConfig
    # must not disable existing loggers or replace root handlers.
    import logging

    app_logger = logging.getLogger("alcove.test434")
    root = logging.getLogger()
    root_level, root_handlers = root.level, list(root.handlers)
    assert await run_startup_migrations(engine) == "current"
    assert app_logger.disabled is False
    assert root.level == root_level
    assert list(root.handlers) == root_handlers

    owner = uuid4()
    integration_session.add(
        UserStore(id=owner, username=f"guard-{owner}", email=f"{owner}@example.test")
    )
    await integration_session.commit()
    pad = PadStore(
        id=uuid4(),
        owner_id=owner,
        display_name="guard pad",
        data={"elements": []},
        sharing_policy="private",
        whitelist=[],
    )
    integration_session.add(pad)
    await integration_session.commit()
    assert pad.workspace_id is not None
