"""Regression tests for the 2026-12-19 OOM (lot F).

Root cause: ``UserStore.pads`` was ``lazy="selectin"``, so *every*
UserStore load (users/me, workspaces, pad/new, login, export...)
materialized the owner's whole library, ``data`` included
(5,323 pads / 1.33 GiB of text on the real account). Three
concurrent requests OOM-killed the backend twice.

These tests pin the fix on a synthetic heavy library:
- the relationships refuse implicit loading (``lazy="raise"``);
- users/me, workspaces and pad/new emit no SELECT of ``pads.data``;
- three concurrent metadata loads stay memory-bounded;
- ``UserStore.get_open_pads`` projects ids/metadata only;
- the access log records route template/status/duration, no content.
"""

import asyncio
import json
import logging
import sqlite3
import tracemalloc
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from database.database import get_session
from database.models.pad_member_model import PadMemberStore
from database.models.pad_model import PadStore
from database.models.sharing_model import FolderMemberStore
from database.models.user_model import UserStore
from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore
from dependencies import require_auth
from routers.pad_router import pad_router
from routers.users_router import users_router
from routers.workspaces_router import workspaces_router
from services.access_log import AccessLogMiddleware

USER = uuid4()
WS = uuid4()
PAD_COUNT = 30
PAD_BYTES = 256 * 1024  # ~7.5 MiB of synthetic content in total

USER_COLS = (
    "id CHAR(32) PRIMARY KEY, created_at DATETIME, updated_at DATETIME, "
    "username VARCHAR, email VARCHAR, email_verified BOOLEAN, name VARCHAR, "
    "given_name VARCHAR, family_name VARCHAR, roles JSON, folders JSON, "
    "open_pads JSON, last_selected_pad CHAR(32), active_workspace_id CHAR(32)"
)
PAD_COLS = (
    "id CHAR(32) PRIMARY KEY, created_at DATETIME, updated_at DATETIME, "
    "owner_id CHAR(32), display_name VARCHAR, data JSON, sharing_policy VARCHAR, "
    "whitelist JSON, theme VARCHAR, is_scratch BOOLEAN, pad_type VARCHAR, "
    "tags JSON, folder VARCHAR, thumbnail_url TEXT, source_url TEXT, "
    "source_type VARCHAR, source_author VARCHAR, source_transform VARCHAR, "
    "ingested_at DATETIME, created_via VARCHAR(20), preview_prefix TEXT, "
    "preview_image_md TEXT, preview_image_html TEXT, preview_computed BOOLEAN, "
    "wikilinks TEXT, wikilinks_computed BOOLEAN, content_terms TEXT, content_terms_computed BOOLEAN, search_text TEXT, "
    "deleted_at DATETIME, workspace_id CHAR(32), verified_by_id CHAR(32), verified_by_name VARCHAR, verified_at DATETIME, verification_expires_at DATETIME, verified_version_id CHAR(32), verification_stale_at DATETIME, inbox_captured BOOLEAN, inbox_triaged_at DATETIME, inbox_proposal_id CHAR(32)"
)


def _loose_table(model):
    cols = ", ".join(f'"{c.name}"' for c in model.__table__.columns)
    return f"CREATE TABLE pad_ws.{model.__tablename__} ({cols})"


@pytest.fixture()
def env(tmp_path):
    # File-backed so the concurrency test gets real separate
    # connections (StaticPool's single connection would deadlock
    # three gathered sessions).
    main_db = tmp_path / "main.db"
    pad_db = tmp_path / "pad_ws.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{main_db}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    statements: list[str] = []

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_any(dbapi_connection, _record):
        dbapi_connection.execute(f"ATTACH DATABASE '{pad_db}' AS pad_ws")
        # readable_filter uses PG ``user = ANY(pads.whitelist)``;
        # SQLite has no ANY. The synthetic pads are private with an
        # empty whitelist, so returning the first element (or None)
        # preserves the semantics this harness needs.
        def _any(value):
            try:
                items = json.loads(value) if isinstance(value, str) else value
            except ValueError:
                return None
            return items[0] if items else None

        dbapi_connection.create_function("ANY", 1, _any)

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text(f"CREATE TABLE pad_ws.users ({USER_COLS})"))
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({PAD_COLS})"))
            for model in (PadMemberStore, FolderMemberStore):
                await conn.execute(text(_loose_table(model)))
            for model in (WorkspaceStore, WorkspaceMemberStore):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(sync, checkfirst=True)
                )
            await conn.execute(
                text(
                    "INSERT INTO pad_ws.users (id, created_at, updated_at, "
                    "username, email, email_verified, name, roles, folders, "
                    "open_pads, active_workspace_id) VALUES (:id, "
                    "'2026-12-19 00:00:00', '2026-12-19 00:00:00', 'heavy', "
                    "'heavy@example.test', 1, 'Heavy', '[]', '[]', '[]', :ws)"
                ),
                {"id": USER.hex, "ws": WS.hex},
            )
            await conn.execute(
                text(
                    "INSERT INTO pad_ws.workspaces (id, created_at, updated_at, "
                    "name, description, owner_id, is_default) VALUES (:id, "
                    "'2026-12-19 00:00:00', '2026-12-19 00:00:00', 'Default', "
                    "NULL, :owner, 1)"
                ),
                {"id": WS.hex, "owner": USER.hex},
            )
            await conn.execute(
                text(
                    "INSERT INTO pad_ws.workspace_members (id, created_at, "
                    "updated_at, workspace_id, user_id, role) VALUES (:id, "
                    "'2026-12-19 00:00:00', '2026-12-19 00:00:00', :ws, "
                    ":user, 'owner')"
                ),
                {"id": uuid4().hex, "ws": WS.hex, "user": USER.hex},
            )
            body = json.dumps({"content": "x" * PAD_BYTES, "format": "markdown"})
            for i in range(PAD_COUNT):
                await conn.execute(
                    text(
                        "INSERT INTO pad_ws.pads (id, created_at, updated_at, "
                        "owner_id, display_name, data, sharing_policy, "
                        "whitelist, is_scratch, pad_type, tags, "
                        "preview_computed, wikilinks_computed, workspace_id) "
                        "VALUES (:id, '2026-12-19 00:00:00', "
                        "'2026-12-19 00:00:00', :owner, :name, :data, "
                        "'private', '[]', 0, 'document', '[]', 1, 1, :ws)"
                    ),
                    {
                        "id": uuid4().hex, "owner": USER.hex,
                        "name": f"Heavy {i}", "data": body, "ws": WS.hex,
                    },
                )

    asyncio.run(setup())
    statements.clear()
    # ARRAY columns (whitelist/tags) bind Python lists, which sqlite3
    # rejects; serialize them as JSON for this harness only and
    # restore the default (rejecting) adapter afterwards.
    sqlite3.register_adapter(
        list, lambda v: json.dumps([str(x) for x in v]))

    def _reject_list(value):
        raise sqlite3.ProgrammingError(
            "Error binding parameter: type 'list' is not supported")

    app = FastAPI()
    app.include_router(users_router, prefix="/api/users")
    app.include_router(workspaces_router, prefix="/api/workspaces")
    app.include_router(pad_router, prefix="/api/pad")

    async def override_session():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(
        id=USER, username="heavy", email="heavy@example.test",
        email_verified=True, name="Heavy", given_name=None,
        family_name=None, roles=[],
    )
    with TestClient(app) as client:
        yield client, factory, statements
    sqlite3.register_adapter(list, _reject_list)


def _selects_of_pad_data(statements):
    """Library-wide `data` selects.

    A by-id select of the single pad being created/read is fine
    (pad/new refreshes the row it just inserted); what must never
    come back is selecting `data` across the owner's library.
    """
    return [
        s for s in statements
        if s.lstrip().upper().startswith("SELECT")
        and "pads.data" in s
        and "pads.id =" not in s
        and "pads.id IN" not in s.upper()
    ]


def test_relationships_refuse_implicit_loading():
    assert UserStore.pads.property.lazy == "raise"
    assert PadStore.owner.property.lazy == "raise"


def test_users_me_workspaces_pad_new_never_select_pad_data(env, monkeypatch):
    client, _factory, statements = env
    # No Redis in this harness; pad creation caches after commit.
    from domain.pad import Pad

    async def _no_cache(self):
        return None

    monkeypatch.setattr(Pad, "cache", _no_cache)
    from cache import RedisClient

    async def _fake_redis(cls):
        return SimpleNamespace()

    monkeypatch.setattr(
        RedisClient, "get_instance", classmethod(_fake_redis))

    resp = client.get("/api/users/me")
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["pads"]) == PAD_COUNT
    assert _selects_of_pad_data(statements) == [], statements
    statements.clear()

    resp = client.get("/api/workspaces")
    assert resp.status_code == 200, resp.text
    assert _selects_of_pad_data(statements) == [], statements
    statements.clear()

    resp = client.post("/api/pad/new", json={"pad_type": "document"})
    assert resp.status_code == 200, resp.text
    assert _selects_of_pad_data(statements) == [], statements


def test_user_store_accessors_and_open_pads_are_metadata_only(env):
    _client, factory, statements = env

    async def check():
        async with factory() as session:
            user = await UserStore.get_by_id(session, USER)
            assert user is not None and user.username == "heavy"
            with pytest.raises(InvalidRequestError):
                _ = user.pads
            assert await UserStore.get_by_username(session, "heavy") is not None
            assert await UserStore.get_by_email(
                session, "heavy@example.test") is not None
            assert len(await UserStore.get_all(session)) == 1
            summaries = await UserStore.get_open_pads(session, USER)
            assert len(summaries) == PAD_COUNT
            assert all("data" not in s for s in summaries)
            assert await UserStore.get_open_pads(session, uuid4()) == []

    statements.clear()
    asyncio.run(check())
    assert _selects_of_pad_data(statements) == [], statements


def test_three_concurrent_metadata_loads_stay_memory_bounded(env):
    _client, factory, statements = env

    async def one_round():
        async with factory() as session:
            user = await UserStore.get_by_id(session, USER)
            summaries = await UserStore.get_open_pads(session, USER)
            return user.username, len(summaries)

    async def run():
        return await asyncio.gather(*(one_round() for _ in range(3)))

    statements.clear()
    tracemalloc.start()
    try:
        results = asyncio.run(run())
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert results == [("heavy", PAD_COUNT)] * 3
    assert _selects_of_pad_data(statements) == [], statements
    # The synthetic library holds ~7.5 MiB of pad content; three
    # concurrent metadata loads must stay far below even one copy.
    assert peak < 2 * 1024 * 1024, f"peak {peak} bytes"


def test_pad_owner_access_raises_instead_of_loading(env):
    _client, factory, _statements = env

    async def check():
        async with factory() as session:
            from sqlalchemy import select

            pad = (await session.execute(
                select(PadStore.id, PadStore.owner_id).limit(1)
            )).first()
            store = await PadStore.get_by_id(session, pad.id)
            assert store is not None
            with pytest.raises(InvalidRequestError):
                _ = store.owner

    asyncio.run(check())


def test_access_log_records_route_status_duration_only(caplog):
    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)

    @app.get("/api/pad/{pad_id}")
    async def read_pad(pad_id: str):
        return {"ok": True}

    with caplog.at_level(logging.INFO, logger="alcove.access"):
        with TestClient(app) as client:
            resp = client.get("/api/pad/secret-pad-id?token=secret-token")
    assert resp.status_code == 200
    lines = [r.getMessage() for r in caplog.records
             if r.name == "alcove.access"]
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["method"] == "GET"
    assert record["route"] == "/api/pad/{pad_id}"
    assert record["status"] == 200
    assert isinstance(record["duration_ms"], (int, float))
    assert "secret" not in lines[0]
