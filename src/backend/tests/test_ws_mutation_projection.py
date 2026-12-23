"""Per-frame authorization must recheck grants without loading the scene."""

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
    owner, guest, pad = uuid4(), uuid4(), uuid4()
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
            " VALUES (:i, :o, 'Docs', :u, 'editor')"
        ), dict(i=uuid4().hex, o=owner.hex, u=guest.hex))

    queries = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def capture(conn, cursor, statement, *args):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append(statement)

    publish = AsyncMock()
    monkeypatch.setattr(ws_router, "publish_event_to_redis", publish)
    factory = async_sessionmaker(engine)
    data = {"elements": [{"id": "b"}, {"id": "a"}]}

    async def send(user, kind="scene_update", pid=pad, writable=True):
        queries.clear()
        publish.reset_mock()
        principal = SimpleNamespace(id=user, has_scope=lambda scope: writable and scope == "pads:write")
        return await ws_router._handle_received_data(
            json.dumps({"type": kind, "data": data}), pid, principal,
            None, "stream", "conn", factory,
        )

    try:
        yield SimpleNamespace(engine=engine, owner=owner, guest=guest, pad=pad,
                              send=send, queries=queries, publish=publish, data=data)
    finally:
        await engine.dispose()


@pytest.mark.parametrize("kind", ["scene_update", "appstate_update"])
async def test_owner_frame_projection_and_payload(scene, kind):
    assert await scene.send(scene.owner, kind)
    assert len(scene.queries) == 1
    columns = scene.queries[0].split("FROM")[0].removeprefix("SELECT ").strip()
    assert {c.split(".")[-1] for c in columns.split(", ")} == {
        "id", "owner_id", "sharing_policy", "whitelist", "folder",
    }
    scene.publish.assert_awaited_once()
    client, stream, message = scene.publish.await_args.args
    assert (client, stream) == (None, "stream")
    assert message.timestamp.utcoffset().total_seconds() == 0
    assert message.model_dump(exclude={"timestamp"}) == {
        "type": kind, "pad_id": str(scene.pad), "user_id": str(scene.owner),
        "connection_id": "conn", "data": scene.data,
    }


async def test_folder_editor_direct_override_and_public_read_only(scene):
    assert await scene.send(scene.guest)
    scene.publish.assert_awaited_once()
    async with scene.engine.begin() as conn:
        await conn.execute(text(
            "INSERT INTO pad_ws.pad_members(id, pad_id, user_id, role)"
            " VALUES (:i, :p, :u, 'viewer')"
        ), dict(i=uuid4().hex, p=scene.pad.hex, u=scene.guest.hex))
    assert not await scene.send(scene.guest)
    scene.publish.assert_not_awaited()
    async with scene.engine.begin() as conn:
        await conn.execute(text("UPDATE pad_ws.pad_members SET role='editor'"))
    assert await scene.send(scene.guest)
    async with scene.engine.begin() as conn:
        await conn.execute(text("UPDATE pad_ws.pads SET sharing_policy='public'"))
    assert not await scene.send(scene.guest)
    scene.publish.assert_not_awaited()
    assert await scene.send(scene.owner)


async def test_unknown_pad_scope_and_existing_soft_delete_behavior(scene):
    assert not await scene.send(scene.owner, writable=False)
    assert not scene.queries
    scene.publish.assert_not_awaited()
    assert not await scene.send(scene.owner, pid=uuid4())
    scene.publish.assert_not_awaited()
    # This per-frame check historically looks up by PK alone. The separate
    # periodic access check handles loss of read access on an open socket.
    async with scene.engine.begin() as conn:
        await conn.execute(text("UPDATE pad_ws.pads SET deleted_at='2026-01-01 00:00:00'"))
    assert await scene.send(scene.owner)
