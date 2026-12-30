import asyncio
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import ARRAY, JSON, text
from test_workspaces62_strict import (
    BOB,
    CAROL,
    OUTSIDER,
    _create,
    _default,
    _loose_table,
    env,  # noqa: F401
)

from application.bookmarks_csv import MAX_BYTES, MAX_ROWS, valid_url
from application.pad_writes import PadWriteService
from database.models import IdempotencyRecordStore
from routers.pad_router import pad_router

CSV = Path(__file__).with_name("fixtures").joinpath("bookmarks.csv").read_bytes()
PATH = "/api/pad/import/bookmarks-csv"


@pytest.fixture
def bookmarks(env, monkeypatch):  # noqa: F811
    client, factory, state = env
    client.app.include_router(pad_router, prefix="/api/pad")
    monkeypatch.setattr(
        "application.tag_control.rules_for_creation_tags", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(PadWriteService, "_reindex", lambda *args: None)
    monkeypatch.setattr("application.pad_writes.schedule_pad_event", lambda *args: None)

    async def setup():
        async with factory() as session:
            dialect = session.get_bind().dialect
            dialect.colspecs = {**dialect.colspecs, ARRAY: JSON}
            await session.execute(
                text("ALTER TABLE pad_ws.pads ADD COLUMN search_text TEXT")
            )
            await session.execute(text(_loose_table(IdempotencyRecordStore)))
            await session.commit()

    asyncio.run(setup())
    return client, factory, state


def test_preview_resume_and_isolation(bookmarks):
    client, factory, state = bookmarks
    home = _default(client)["id"]
    team = _create(client)["id"]
    path = PATH + "?workspace_id=" + team
    for uid, role in [(BOB, "viewer"), (CAROL, "editor")]:
        assert client.post(
            f"/api/workspaces/{team}/members", json={"user_id": str(uid), "role": role}
        ).is_success

    def statuses(response):
        assert response.is_success, response.text
        return [r["status"] for r in response.json()["items"]]

    preview = ["would_create", "duplicate", "invalid", "would_create"]
    assert statuses(client.post(path, content=CSV)) == preview
    write = path + "&dry_run=false"
    assert statuses(
        client.post(
            write, content=b"\xef\xbb\xbfurl;title\nhttps://example.test/b;Original"
        )
    ) == ["created"]
    assert statuses(client.post(write, content=CSV)) == [
        "created",
        "duplicate",
        "invalid",
        "duplicate",
    ]
    assert statuses(client.post(write, content=CSV)) == [
        "duplicate",
        "duplicate",
        "invalid",
        "duplicate",
    ]

    async def verify():
        async with factory() as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT display_name,source_type,folder,tags,data FROM pad_ws.pads "
                        "WHERE source_url IS NOT NULL ORDER BY source_url"
                    )
                )
            ).all()
            assert len(rows) == 2
            assert rows[0][:3] == ("Notes, A", "bookmarks-csv", "Docs")
            assert '["one", "two"]' in rows[0].tags
            assert "2026-01-01" in rows[0].data
            assert rows[1].display_name == "Original"

    asyncio.run(verify())
    assert statuses(client.post(PATH + "?workspace_id=" + home, content=CSV)) == preview
    state["user"] = CAROL
    assert statuses(client.post(path, content=CSV)) == preview
    state["user"] = BOB
    assert client.post(write, content=CSV).status_code == 403
    state["user"] = OUTSIDER
    for target in (path, write, PATH + "?workspace_id=" + str(uuid4())):
        response = client.post(target, content=CSV)
        assert response.status_code == 404
        assert response.json() == {"detail": "Workspace not found"}


def test_limits(bookmarks):
    client, _, _ = bookmarks
    for body, code in [
        (b"x" * (MAX_BYTES + 1), 413),
        (b"url\n" + b"https://example.test\n" * (MAX_ROWS + 1), 413),
        (b"title\na", 422),
        (b"url\n\xff", 422),
        (b'url\n"abc', 422),
    ]:
        assert client.post(PATH + "?dry_run=false", content=body).status_code == code


@pytest.mark.parametrize(
    "url",
    [
        "file:///tmp",
        "data:text/html,a",
        "https://",
        "https://a:bad",
        "http://[",
        "https://a b",
        "https://user@host",
    ],
)
def test_invalid_url(url):
    assert not valid_url(url)


def test_default_preview_rolls_back_first_use(bookmarks):
    client, factory, _ = bookmarks
    response = client.post(PATH, content=CSV)
    assert response.json()["dry_run"] is True

    async def verify():
        async with factory() as session:
            assert not await session.scalar(
                text("SELECT count(*) FROM pad_ws.pads WHERE workspace_id IS NOT NULL")
            )

    asyncio.run(verify())
    assert (
        client.post(PATH + "?dry_run=false", content=CSV).json()["items"][0]["status"]
        == "created"
    )
