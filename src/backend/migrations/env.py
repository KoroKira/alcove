"""Alembic environment — async-aware, wired to the app's models and schema.

Reuses the app's DATABASE_URL (built from POSTGRES_* env vars) and Base.metadata
so autogenerate sees every model. Targets the `pad_ws` schema.
"""
import asyncio
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config
from sqlalchemy.schema import CreateSchema

from alembic import context

# Import the app's metadata + connection details (single source of truth).
from database.database import DATABASE_URL
from database.models import Base, SCHEMA_NAME

config = context.config
# ConfigParser treats percent signs in URL-encoded passwords as interpolation
# markers. Escape them for Alembic's config layer; SQLAlchemy receives the
# original single-percent URL after interpolation.
config.set_main_option("sqlalchemy.url", DATABASE_URL.replace("%", "%%"))

# #434: when the API process runs migrations at startup
# (database/migration_runner.py passes its connection through
# config.attributes), fileConfig would disable every existing
# logger, force root to WARN and replace the app handlers for the
# rest of the process life. Only the Alembic CLI configures logging,
# and even there existing loggers stay enabled.
if config.config_file_name is not None and config.attributes.get("connection") is None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _include_object(obj, name, type_, reflected, compare_to):
    # Only manage objects in our schema.
    if type_ == "table":
        return getattr(obj, "schema", None) in (SCHEMA_NAME, None)
    return True


def do_run_migrations(connection: Connection) -> None:
    connection.execute(CreateSchema(SCHEMA_NAME, if_not_exists=True))
    connection.commit()
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table_schema=SCHEMA_NAME,
        include_schemas=True,
        include_object=_include_object,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_offline() -> None:
    context.configure(
        url=DATABASE_URL,
        target_metadata=target_metadata,
        version_table_schema=SCHEMA_NAME,
        include_schemas=True,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
elif config.attributes.get("connection") is not None:
    # Startup path (database/migration_runner.py): the caller already
    # holds a connection (and the advisory lock on that session) and
    # invokes us via run_sync inside the running event loop, so no
    # asyncio.run here. CLI invocations keep the async path below.
    do_run_migrations(config.attributes["connection"])
else:
    asyncio.run(run_async_migrations())
