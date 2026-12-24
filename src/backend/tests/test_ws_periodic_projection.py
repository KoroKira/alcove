"""Periodic WS access re-check must authorize without loading the pad.

``check_pad_access`` runs every 30 s per open socket (and on every
revocation event) and only returns a boolean. It used to go through
PadAccess, which selects every column including ``data`` and then
re-reads/JSON-decodes the whole Redis-cached pad. The re-check now
loads the same authorization projection as the per-mutation path,
plus ``deleted_at`` so a trashed pad still reads as not found.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from database.models import PadStore
from database.models.pad_member_model import PadMemberStore
from database.models.sharing_model import FolderMemberStore
from routers import ws_router


@pytest.fixture
async def scene(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    owner, guest, stranger, pad = uuid4(), uuid4(), uuid4(), uuid4()
    async with engine.begin() as conn:
        await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
        cols = ", ".join(f'"{c.name}"' for c in PadStore.__table__.columns)
        await conn.execute(text(f"CREATE TABLE pad_ws.pads ({cols}, PRIMARY KEY(id))"))
        for model in (PadMemberStore, FolderMemberStore):
            await conn.run_sync(model.__table__.create)
        await conn.execute(text(
            "INSERT INTO pad_ws.pads(id, owner_id, sharing_policy, folder, data)"
            " VALUES (:p, :o, 'private', 'Docs', :d)"
        ), dict(p=pad.hex, o=owner.hex, d=json.dumps({"dummy": "x" * 200_000})))
        await conn.execute(text(
            "INSERT INTO pad_ws.folder_members(id, owner_id, folder, user_id, role)"
            " VALUES (:i, :o, 'Docs', :u, 'viewer')"
        ), dict(i=uuid4().hex, o=owner.hex, u=guest.hex))

    queries = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def capture(conn, cursor, statement, *args):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append(statement)

    # The boolean re-check must never materialize the pad or its cache.
    monkeypatch.setattr(
        ws_router.Pad, "get_by_id",
        AsyncMock(side_effect=AssertionError("periodic check loaded the pad")))
    monkeypatch.setattr(
        ws_router, "PadAccess",
        lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError("periodic check went through PadAccess")))

    factory = async_sessionmaker(engine)

    async def check(user, pid=pad):
        queries.clear()
        async with factory() as session:
            return await ws_router.check_pad_access(
                pid, SimpleNamespace(id=user), session)

    try:
        yield SimpleNamespace(engine=engine, owner=owner, guest=guest,
                              stranger=stranger, pad=pad, check=check,
                              queries=queries)
    finally:
        await engine.dispose()


async def test_owner_check_is_a_projection(scene):
    assert await scene.check(scene.owner) == (True, None)
    pad_selects = [q for q in scene.queries if "pads" in q.split("FROM")[-1][:40]]
    assert len(pad_selects) == 1
    columns = pad_selects[0].split("FROM")[0].removeprefix("SELECT ").strip()
    assert {c.split(".")[-1] for c in columns.split(", ")} == {
        "id", "owner_id", "sharing_policy", "whitelist", "folder", "deleted_at",
    }


async def test_decisions_and_reasons_unchanged(scene):
    assert await scene.check(scene.guest) == (True, None)  # folder viewer
    assert await scene.check(scene.stranger) == (
        False, "Not authorized to access this pad")
    assert await scene.check(scene.owner, uuid4()) == (False, "Pad not found")
    async with scene.engine.begin() as conn:
        await conn.execute(text(
            "UPDATE pad_ws.pads SET sharing_policy='public'"))
    assert await scene.check(scene.stranger) == (True, None)
    async with scene.engine.begin() as conn:
        await conn.execute(text(
            "UPDATE pad_ws.pads SET sharing_policy='private',"
            " deleted_at='2026-01-01 00:00:00'"))
    # Trashed while the socket is open: the periodic check closes it.
    assert await scene.check(scene.owner) == (False, "Pad not found")
    assert await scene.check(scene.guest) == (False, "Pad not found")
