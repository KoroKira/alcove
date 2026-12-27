"""f97c0ffee020 (#26): drop the legacy JSONB embedding column.

Structure (SQLite, local): idempotent upgrade/downgrade guarded by
inspect, downgrade refills ``embedding`` from ``embedding_vec`` (or
``'[]'``) as NOT NULL, ``chunk_text`` never touched. PostgreSQL SQL
(backfill/notice/restore) is pinned textually here and its casts are
exercised on a real server in the integration test; CI also replays
the whole chain (downgrade c8d1f2a3b4e5 + upgrade head).
"""

import importlib.util
import json
from pathlib import Path

import pytest

MIGRATION = (Path(__file__).resolve().parents[1] / "migrations" / "versions"
             / "f97c0ffee020_drop_jsonb_embedding.py")


def _load():
    spec = importlib.util.spec_from_file_location("mig_f97c", MIGRATION)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    return mig


def test_revision_chain():
    mig = _load()
    assert mig.revision == "f97c0ffee020"
    assert mig.down_revision == "f96c0ffee019"


def test_postgres_sql_backfills_768_only_then_reports_and_restores():
    mig = _load()
    backfill = " ".join(mig._BACKFILL_SQL.split())
    assert "SET embedding_vec = embedding::text::vector" in backfill
    assert "WHERE embedding_vec IS NULL" in backfill
    assert "jsonb_typeof(embedding) = 'array'" in backfill
    assert "jsonb_array_length(embedding) = 768" in backfill
    assert "chunk_text" not in backfill
    notice = " ".join(mig._NOTICE_SQL.split())
    assert "RAISE NOTICE" in notice and "embedding_vec IS NULL" in notice
    restore = " ".join(mig._RESTORE_SQL.split())
    assert "embedding_vec::text::jsonb" in restore
    assert "'[]'::jsonb" in restore
    assert "chunk_text" not in restore


def test_sqlite_upgrade_downgrade_idempotent_and_text_kept():
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, inspect, text as sa_text

    mig = _load()
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa_text("ATTACH DATABASE ':memory:' AS pad_ws"))
        conn.execute(sa_text(
            "CREATE TABLE pad_ws.pad_embeddings (id CHAR(32) PRIMARY KEY, "
            "pad_id CHAR(32) NOT NULL, chunk_index INTEGER NOT NULL, "
            "chunk_text TEXT NOT NULL, embedding JSON NOT NULL, "
            "embedding_vec TEXT)"))
        conn.execute(sa_text(
            "INSERT INTO pad_ws.pad_embeddings VALUES "
            "('a', 'p', 0, 'ok', '[0.5,0.25]', '[0.5,0.25]'), "
            "('b', 'p', 1, 'bad dim', '[1.0]', NULL)"))

        def columns():
            return {c["name"]: c for c in inspect(conn).get_columns(
                "pad_embeddings", schema="pad_ws")}

        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()
            mig.upgrade()  # idempotent replay (ORM-bootstrapped schema)
            assert "embedding" not in columns()
            assert conn.execute(sa_text(
                "SELECT id, chunk_text FROM pad_ws.pad_embeddings "
                "ORDER BY id")).all() == [("a", "ok"), ("b", "bad dim")]

            mig.downgrade()
            mig.downgrade()  # idempotent
            cols = columns()
            assert cols["embedding"]["nullable"] is False
            rows = conn.execute(sa_text(
                "SELECT id, chunk_text, embedding FROM pad_ws.pad_embeddings "
                "ORDER BY id")).all()
            assert [(r[0], r[1], json.loads(r[2])) for r in rows] == [
                ("a", "ok", [0.5, 0.25]),
                ("b", "bad dim", []),  # wrong-dim vector lost at the drop
            ]


def test_upgrade_is_noop_without_table():
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, text as sa_text

    mig = _load()
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa_text("ATTACH DATABASE ':memory:' AS pad_ws"))
        with Operations.context(MigrationContext.configure(conn)):
            mig.upgrade()
            mig.downgrade()


@pytest.mark.integration
async def test_postgres_casts_round_trip_768(integration_session):
    """The exact casts of the migration, on real PostgreSQL + pgvector."""
    from sqlalchemy import text as sa_text

    vector = [0.5, -0.25, 1e-05] + [0.0] * 765
    as_json = json.dumps(vector)  # jsonb text keeps ", " separators
    restored = (await integration_session.execute(sa_text(
        "SELECT (CAST(:j AS jsonb)::text::vector)::text::jsonb"
    ), {"j": as_json})).scalar_one()
    assert restored == pytest.approx(vector, abs=1e-6)
    dims = (await integration_session.execute(sa_text(
        "SELECT vector_dims(CAST(:j AS jsonb)::text::vector)"
    ), {"j": as_json})).scalar_one()
    assert dims == 768
