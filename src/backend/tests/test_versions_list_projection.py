"""Version-history list projection (audit 2026-12-23).

Opening a pad's history panel used to load the full ``data`` snapshot
of up to 50 versions (``select(PadVersion)`` in ``list_for_pad``)
although the panel only renders id/type/reason/date. These tests pin
the exact response shape/order/limit and assert no SELECT on
``pad_versions`` asks for the ``data`` column.
"""

import json
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from database.models.version_model import PadVersion

PAD, OTHER_PAD = uuid4(), uuid4()
BIG_DATA = json.dumps({"content": "x" * 200_000, "format": "markdown"})


@pytest.fixture()
def env():
    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    version_selects = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") \
                and "pad_versions" in statement:
            version_selects.append(statement)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            cols = ", ".join(
                f'"{c.name}"' for c in PadVersion.__table__.columns)
            await conn.execute(
                text(f"CREATE TABLE pad_ws.pad_versions ({cols})"))
            rows = []
            for i in range(55):
                rows.append((uuid4(), PAD, "document",
                             "manual" if i % 3 else "auto",
                             f"2026-12-23 00:{i:02d}:00+00:00"))
            rows.append((uuid4(), OTHER_PAD, "canvas", "manual",
                         "2026-12-23 01:00:00+00:00"))
            for vid, pad_id, pad_type, reason, created in rows:
                await conn.execute(text(
                    "INSERT INTO pad_ws.pad_versions"
                    " (id, pad_id, data, pad_type, snapshot_reason,"
                    "  created_at)"
                    " VALUES (:i,:p,:d,:t,:r,:c)"),
                    {"i": vid.hex, "p": pad_id.hex, "d": BIG_DATA,
                     "t": pad_type, "r": reason, "c": created})
            return rows

    return factory, version_selects, setup


async def test_list_for_pad_metadata_shape_order_and_limit(env):
    factory, version_selects, setup = env
    rows = await setup()
    async with factory() as session:
        history = await PadVersion.list_for_pad(session, PAD)
    # Default limit 50, newest first, other pad excluded.
    assert len(history) == 50
    expected = sorted(
        (r for r in rows if r[1] == PAD), key=lambda r: r[4],
        reverse=True)[:50]
    assert [h["id"] for h in history] == [str(r[0]) for r in expected]
    first = history[0]
    assert first == {
        "id": str(expected[0][0]),
        "pad_id": str(PAD),
        "pad_type": "document",
        "snapshot_reason": expected[0][3],
        "author_id": None,
        "author_type": None,
        "reason": None,
        "created_at": "2026-12-23T00:54:00+00:00",
    }
    assert all("data" not in h for h in history)
    # SQL guard: the list query never asks for the snapshot column.
    assert version_selects
    for stmt in version_selects:
        assert "pad_versions.data" not in stmt


async def test_list_for_pad_empty_and_custom_limit(env):
    factory, _selects, setup = env
    await setup()
    async with factory() as session:
        assert await PadVersion.list_for_pad(session, uuid4()) == []
        limited = await PadVersion.list_for_pad(session, PAD, limit=3)
    assert [h["created_at"] for h in limited] == [
        "2026-12-23T00:54:00+00:00",
        "2026-12-23T00:53:00+00:00",
        "2026-12-23T00:52:00+00:00",
    ]
