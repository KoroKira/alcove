"""Fixtures for integration tests backed by real PostgreSQL and Redis."""

import asyncio
import os
from collections.abc import AsyncIterator

import pytest
from redis import asyncio as aioredis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool


def _required_url(name: str) -> str:
    value = os.getenv(name)
    if not value:
        pytest.skip(f"{name} is not configured; run the PostgreSQL/Redis integration job")
    return value


@pytest.fixture(scope="session")
def integration_database_url() -> str:
    return _required_url("TEST_DATABASE_URL")


@pytest.fixture(scope="session")
def integration_redis_url() -> str:
    return _required_url("TEST_REDIS_URL")


@pytest.fixture
async def integration_engine(integration_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(integration_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            started_at = (
                await connection.exec_driver_sql("SELECT now()")
            ).scalar_one()
        yield engine
        await _purge_test_embeddings(engine, started_at)
    finally:
        await engine.dispose()


async def _purge_test_embeddings(engine: AsyncEngine, started_at) -> None:
    """Drop the chunk embeddings this test committed, then VACUUM.

    The integration job runs every test against one shared database.
    Since #26 every RAG read (/rag/knn, /related-pads, graph, MCP
    similar) goes through the approximate HNSW index, and the tests'
    synthetic vectors are degenerate on purpose (one-hot directions,
    a 200-chunk pad of identical vectors): left behind, a few hundred
    exact duplicates of the same two directions fragment the HNSW
    graph so badly that even a strict iterative scan cannot reach a
    later test's rows (CI 2026-12-27: 4 KNN/related/graph tests red in
    the full suite, green alone). Each test now leaves pad_embeddings
    as it found it; VACUUM lets pgvector unlink the dead elements from
    the graph instead of keeping them as navigation nodes. Rows seeded
    before the suite (prepare-existing-db, checked again by the
    post-test backfill/restore steps) predate ``started_at``.
    """
    from database.models.embedding_model import PadEmbedding

    table = PadEmbedding.__table__
    qualified = f"{table.schema}.{table.name}"
    async with engine.connect() as connection:
        connection = await connection.execution_options(
            isolation_level="AUTOCOMMIT"
        )
        exists = (await connection.exec_driver_sql(
            f"SELECT to_regclass('{qualified}')"
        )).scalar_one()
        if exists is None:  # a migration test dropped the schema
            return
        deleted = await connection.execute(
            table.delete().where(table.c.created_at >= started_at)
        )
        if deleted.rowcount:
            await connection.exec_driver_sql(f"VACUUM {qualified}")


@pytest.fixture
async def integration_session(integration_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    factory = async_sessionmaker(integration_engine, expire_on_commit=False)
    async with factory() as session:
        yield session
        await session.rollback()
    await _drain_background_tasks_and_dispose_global_engine()


async def _drain_background_tasks_and_dispose_global_engine() -> None:
    """Keep the app-global engine pool from leaking across test loops.

    Code under test (webhook fan-out on pad writes, server-side indexing)
    opens sessions on the global engine, not on the NullPool integration
    engine. Its pooled asyncpg connection stays bound to this test's
    event loop; the next integration test runs on a fresh loop and the
    pool pre-ping then dies with "got Future attached to a different
    loop" (seen 2026-12-17: test_startup_migrations right after the
    Recall create test, whose webhook task had bound the pool). Drain
    the fire-and-forget tasks and dispose the pool here, still on the
    loop that created the connections.
    """
    import services.pad_indexing as pad_indexing
    import services.webhooks as webhooks

    loop = asyncio.get_running_loop()
    tasks = [
        task
        for task in (*webhooks._background, *pad_indexing._background)
        if not task.done() and task.get_loop() is loop
    ]
    if tasks:
        try:
            await asyncio.wait_for(
                asyncio.gather(*tasks, return_exceptions=True), timeout=10
            )
        except TimeoutError:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    from database.database import engine

    await engine.dispose()


@pytest.fixture
async def integration_redis(integration_redis_url: str) -> AsyncIterator[aioredis.Redis]:
    client = aioredis.from_url(integration_redis_url, decode_responses=True)
    await client.ping()
    try:
        yield client
    finally:
        await client.aclose()


@pytest.fixture(autouse=True)
def _no_background_indexing(monkeypatch):
    """Tests opt in to server-side indexing explicitly; never spawn stray tasks."""
    import services.pad_indexing as pad_indexing
    monkeypatch.setattr(pad_indexing, "ENABLED", False)
    import services.attachment_search as attachment_search
    monkeypatch.setattr(attachment_search, "ENABLED", False)
