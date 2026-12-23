"""Metadata-write pad projection (audit 2026-12-23).

Renaming / tagging / moving a pad (``PadWriteService.update_metadata``,
used by API v1, MCP ``organize_pad`` and agent approvals) used to load
the full ``PadStore`` entity -- detoasting the whole ``data`` JSONB
plus preview/wikilinks/content-terms columns -- although only
identity/ownership/sharing/snapshot metadata is consumed. MCP
``organize_pad`` additionally loaded the full entity just to read
tags/folder/workspace before delegating. These tests pin the exact
semantics and assert no SELECT on ``pads`` asks for content columns.
"""

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event, select, text, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import application.pad_writes as pad_writes
from application.errors import (
    ConflictError,
    PermissionDeniedError,
    ResourceNotFoundError,
)
from application.pad_writes import PadWriteService
from application.principal import Principal
from database.models.audit_event_model import AuditEventStore
from database.models.idempotency_model import IdempotencyRecordStore
from database.models.pad_member_model import PadMemberStore
from database.models.pad_model import PadStore
from database.models.sharing_model import FolderMemberStore

OWNER, EDITOR, STRANGER = uuid4(), uuid4(), uuid4()
PAD, PUBLIC_PAD, DELETED_PAD = uuid4(), uuid4(), uuid4()
WS, OTHER_WS = uuid4(), uuid4()
T0 = datetime(2026, 12, 23, tzinfo=timezone.utc)
BIG_DATA = json.dumps({"content": "x" * 200_000, "format": "markdown"})
CONTENT_COLUMNS = (
    "pads.data", "preview_", "search_text", "thumbnail_url",
    "wikilinks", "content_terms",
)


@pytest.fixture()
def env(monkeypatch):
    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(pad_writes.PadWriteService, "_invalidate_cache", _noop)
    monkeypatch.setattr(pad_writes, "schedule_pad_event", lambda *a, **k: None)
    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    pad_selects = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and "pad_ws.pads" in statement:
            pad_selects.append(statement)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            await conn.execute(text(
                "CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY,"
                " username VARCHAR, name VARCHAR)"))
            pad_cols = ", ".join(f'"{c.name}"' for c in PadStore.__table__.columns)
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({pad_cols})"))
            for model in (PadMemberStore, FolderMemberStore, AuditEventStore,
                          IdempotencyRecordStore):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(sync, checkfirst=True))
            await conn.execute(
                text("INSERT INTO pad_ws.users VALUES (:i, 'ada', 'Ada')"),
                {"i": OWNER.hex})
            for pad_id, policy, deleted in (
                (PAD, "private", None),
                (PUBLIC_PAD, "public", None),
                (DELETED_PAD, "private", "2026-12-23 00:00:00"),
            ):
                await conn.execute(
                    text("INSERT INTO pad_ws.pads (id, owner_id, display_name,"
                         " data, sharing_policy, pad_type, folder, workspace_id,"
                         " deleted_at) VALUES (:i, :o, 'Thermo', :d, :p,"
                         " 'document', 'Docs', :w, :del)"),
                    {"i": pad_id.hex, "o": OWNER.hex, "d": BIG_DATA,
                     "p": policy, "w": WS.hex, "del": deleted})
            for uid, role in ((OWNER, "owner"), (EDITOR, "editor")):
                await conn.execute(
                    text("INSERT INTO pad_ws.pad_members (id, pad_id, user_id, role)"
                         " VALUES (:i, :p, :u, :r)"),
                    {"i": uuid4().hex, "p": PAD.hex, "u": uid.hex, "r": role})
        async with factory() as session:
            await session.execute(
                update(PadStore).values(created_at=T0, updated_at=T0))
            await session.commit()

    asyncio.run(setup())
    return SimpleNamespace(factory=factory, pad_selects=pad_selects)


def _run(env, coro_fn):
    async def go():
        async with env.factory() as session:
            return await coro_fn(PadWriteService(session))

    return asyncio.run(go())


def _assert_no_content_columns(env):
    assert env.pad_selects, "expected at least one SELECT on pads"
    for stmt in env.pad_selects:
        for col in CONTENT_COLUMNS:
            assert col not in stmt, f"content column {col} in: {stmt[:300]}"


def test_update_metadata_owner_editor_and_sql_guard(env):
    resp, replayed = _run(env, lambda svc: svc.update_metadata(
        Principal(id=OWNER), PAD,
        {"display_name": "  Thermo   v2 ", "folder": "Projets", "theme": "dark"},
        T0))
    assert replayed is False
    assert resp["display_name"] == "Thermo v2"
    assert resp["folder"] == "Projets" and resp["theme"] == "dark"
    expected = datetime.fromisoformat(resp["updated_at"])

    # Editor grant can rename too; stale expected still conflicts.
    resp2, _ = _run(env, lambda svc: svc.update_metadata(
        Principal(id=EDITOR), PAD, {"display_name": "Thermo v3"}, expected))
    assert resp2["display_name"] == "Thermo v3"
    with pytest.raises(ConflictError):
        _run(env, lambda svc: svc.update_metadata(
            Principal(id=OWNER), PAD, {"display_name": "Stale"}, expected))
    _assert_no_content_columns(env)


def test_update_metadata_denials_unchanged(env):
    # Stranger on a private pad, and on a public (read-only) pad.
    for pad_id in (PAD, PUBLIC_PAD):
        with pytest.raises(PermissionDeniedError):
            _run(env, lambda svc, p=pad_id: svc.update_metadata(
                Principal(id=STRANGER), p, {"display_name": "Nope"}, T0))
    # Deleted / missing pads are indistinguishable 404s.
    for pad_id in (DELETED_PAD, uuid4()):
        with pytest.raises(ResourceNotFoundError):
            _run(env, lambda svc, p=pad_id: svc.update_metadata(
                Principal(id=OWNER), p, {"display_name": "Nope"}, T0))
    # Workspace move by a non-owner editor: 404 before the write check.
    with pytest.raises(ResourceNotFoundError):
        _run(env, lambda svc: svc.update_metadata(
            Principal(id=EDITOR), PAD, {"workspace_id": str(OTHER_WS)}, T0))
    # Bound credential confined to another workspace: 404.
    with pytest.raises(ResourceNotFoundError):
        _run(env, lambda svc: svc.update_metadata(
            Principal(id=OWNER, workspace_id=OTHER_WS), PAD,
            {"display_name": "Nope"}, T0))
    _assert_no_content_columns(env)


def test_mcp_organize_pad_reads_metadata_projection_only(monkeypatch):
    import routers.mcp_router as mcp

    captured = {}

    class _Result:
        def first(self):
            return SimpleNamespace(
                id=PAD, tags=["alpha"], folder="Docs", workspace_id=WS)

    class _Session:
        async def execute(self, stmt):
            captured["stmt"] = stmt
            return _Result()

    async def fake_update_metadata(self, principal, pad_id, changes, expected):
        captured["changes"] = changes
        return ({"ok": True, "pad_id": str(pad_id), "folder": "Projets",
                 "tags": changes["tags"],
                 "updated_at": "2026-12-23T01:00:00+00:00"}, False)

    monkeypatch.setattr(
        pad_writes.PadWriteService, "update_metadata", fake_update_metadata)
    out = asyncio.run(mcp._tool_organize_pad(
        {"pad_id": str(PAD),
         "expected_updated_at": "2026-12-23T00:00:00+00:00",
         "folder": "Projets", "add_tags": ["beta", "alpha"]},
        OWNER, _Session()))
    assert out["folder"] == "Projets"
    assert out["tags"] == ["alpha", "beta"]
    assert out["workspace_id"] == str(WS)
    sql = str(captured["stmt"].compile(dialect=postgresql.dialect())).lower()
    for col in CONTENT_COLUMNS:
        assert col not in sql, f"content column {col} in organize SELECT"
    assert "pads.tags" in sql
