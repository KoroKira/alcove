"""Run Alembic migrations at application startup (issue #62 follow-up).

Why: until now the pad never migrated itself — deploys had to remember a
manual ``alembic upgrade head`` after the container swap (the c62
workspace-strict migration was applied by hand in prod and demo on
2026-12-16). A forgotten step means new code serving against an old
schema. Startup now owns the upgrade:

* a session-level PostgreSQL advisory lock serialises concurrent
  starters (several uvicorn workers, a replica, a demo seed): the
  first one migrates, the others wait, then observe ``head`` and
  no-op. The lock is held on a dedicated connection for the whole
  upgrade and released even on failure;
* a fresh database (no ``pads`` table) is bootstrapped from the ORM
  metadata exactly like before, then stamped at ``head`` so future
  boots upgrade incrementally instead of replaying history;
* an existing database is upgraded to ``head``. That includes legacy
  databases bootstrapped by ``create_all`` and never stamped: every
  migration guards its DDL with inspect checks, so replaying from the
  baseline on a current-schema database is a no-op walk to ``head``
  (proven in CI-style disposable tests), while a genuinely old schema
  receives the missing steps;
* any failure raises: the lifespan aborts and uvicorn exits instead of
  serving against a half-migrated schema. The previous release /
  image rollback path stays the operator's remedy.

Opt-out: ``ALCOVE_RUN_MIGRATIONS=false`` restores the historical
behaviour (fresh bootstrap only, existing schema untouched) for
operators who migrate out-of-band with ``scripts/db-migrate.sh``
(backup-first procedure, see ``MIGRATIONS.md``). An unrecognised
value is a startup error, never a silent guess.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.schema import CreateSchema

from .models import Base, SCHEMA_NAME

logger = logging.getLogger(__name__)

# Fixed advisory-lock key ("ALCOVE" + lot number); one migrator per DB.
ADVISORY_LOCK_KEY = 0x414C434F56450062

BACKEND_DIR = Path(__file__).resolve().parents[1]

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def migrations_enabled(env: dict | None = None) -> bool:
    """Parse ``ALCOVE_RUN_MIGRATIONS`` (default: enabled)."""
    raw = (env if env is not None else os.environ).get("ALCOVE_RUN_MIGRATIONS")
    if raw is None or raw.strip() == "":
        return True
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise RuntimeError(
        f"ALCOVE_RUN_MIGRATIONS={raw!r} is not a boolean "
        "(expected true/false); refusing to guess at startup"
    )


def _alembic_config(connection):
    from alembic.config import Config

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    # script_location in alembic.ini is relative to the backend dir;
    # pin it absolute so startup works from any working directory
    # (container /app, repo root, tests).
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    # env.py picks this connection up and runs migrations on it
    # synchronously (run_sync), so the advisory lock held on the same
    # session covers the whole upgrade and no second event loop is
    # started inside the lifespan.
    config.attributes["connection"] = connection
    return config


def _current_revisions(sync_conn) -> list[str]:
    insp = inspect(sync_conn)
    if "alembic_version" not in insp.get_table_names(schema=SCHEMA_NAME):
        return []
    rows = sync_conn.execute(
        text(f"SELECT version_num FROM {SCHEMA_NAME}.alembic_version")
    ).scalars()
    return sorted(rows)


def _upgrade_to_head(sync_conn) -> None:
    from alembic import command

    command.upgrade(_alembic_config(sync_conn), "head")


def _stamp_head(sync_conn) -> None:
    from alembic import command

    command.stamp(_alembic_config(sync_conn), "head")


async def run_startup_migrations(engine: AsyncEngine) -> str:
    """Bring the database to ``head``; return what happened.

    Returns one of ``"disabled"``, ``"bootstrapped"``, ``"upgraded"``
    or ``"current"``. Raises on any migration failure — the caller
    (lifespan) must let it propagate so the process exits instead of
    serving on a stale schema.
    """
    if not migrations_enabled():
        logger.warning(
            "ALCOVE_RUN_MIGRATIONS=false: skipping startup migrations; "
            "the schema must be migrated out-of-band (scripts/db-migrate.sh)"
        )
        return "disabled"

    async with engine.connect() as conn:
        # Serialise starters. try-lock first so contention is visible
        # in the logs instead of a silent hang.
        got = (
            await conn.execute(
                text("SELECT pg_try_advisory_lock(:key)"),
                {"key": ADVISORY_LOCK_KEY},
            )
        ).scalar()
        if not got:
            logger.info(
                "Another process is running startup migrations; waiting "
                "for the advisory lock"
            )
            await conn.execute(
                text("SELECT pg_advisory_lock(:key)"),
                {"key": ADVISORY_LOCK_KEY},
            )
        try:
            await conn.execute(CreateSchema(SCHEMA_NAME, if_not_exists=True))
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            # pg_trgm backs the pads search indexes declared in the ORM
            # metadata; a fresh create_all bootstrap needs it first.
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            # unaccent backs pad_ws.fold_chunk_text (folded RAG chunks).
            await conn.execute(text(
                "CREATE EXTENSION IF NOT EXISTS unaccent WITH SCHEMA public"
            ))
            await conn.commit()

            def _has_pads(sync_conn) -> bool:
                return "pads" in inspect(sync_conn).get_table_names(
                    schema=SCHEMA_NAME
                )

            fresh = not await conn.run_sync(_has_pads)
            if fresh:
                logger.info(
                    "Fresh database detected — bootstrapping schema from "
                    "ORM metadata, then stamping Alembic head"
                )
                await conn.run_sync(Base.metadata.create_all)
                await conn.commit()
                await conn.run_sync(_stamp_head)
                await conn.commit()
                revisions = await conn.run_sync(_current_revisions)
                logger.info("Database bootstrapped at Alembic head %s", revisions)
                return "bootstrapped"

            before = await conn.run_sync(_current_revisions)
            if not before:
                logger.warning(
                    "Existing database has no Alembic version stamp "
                    "(legacy create_all bootstrap); replaying migrations "
                    "from the baseline — every step is inspect-guarded, "
                    "so already-applied DDL is skipped"
                )
            else:
                logger.info("Startup migrations: current revision(s) %s", before)
            await conn.run_sync(_upgrade_to_head)
            await conn.commit()
            after = await conn.run_sync(_current_revisions)
            if after == before and before:
                logger.info("Database already at Alembic head %s", after)
                return "current"
            logger.info("Startup migrations applied: %s -> %s", before, after)
            return "upgraded"
        except Exception:
            logger.exception(
                "Startup migrations FAILED — refusing to serve on a "
                "possibly stale schema. Fix the migration, restore the "
                "pre-deploy backup, or roll back the image; "
                "ALCOVE_RUN_MIGRATIONS=false only if you migrate "
                "out-of-band on purpose."
            )
            raise
        finally:
            try:
                await conn.rollback()
                await conn.execute(
                    text("SELECT pg_advisory_unlock(:key)"),
                    {"key": ADVISORY_LOCK_KEY},
                )
                await conn.commit()
            except Exception:
                # Closing the connection releases the session lock
                # anyway; never mask the migration outcome.
                logger.warning(
                    "Could not explicitly release the migration advisory "
                    "lock; connection close will release it",
                    exc_info=True,
                )
