"""Multi-workspace lot 2 (issue #62): scoped reads.

Two layers, like the rest of the suite:

* SQLite harness (always runs): the workspace-scope gate itself, the
  owner-scoped HTTP surfaces (export, trash, activity), non-member
  404s on every scoped surface, MCP ``list_workspaces`` + scoped-tool
  rejection, and argument validation. ``readable_filter`` uses the
  Postgres ``= ANY (whitelist)`` operator, so the positive
  list/search/RAG/MCP isolation proof lives in the integration test
  below (real PostgreSQL, CI integration job).
* Integration test: member of A never sees B's pads through
  list/search/RAG chunks/MCP tools when scoped to A; unscoped reads
  are unchanged; a non-member scope raises instead of leaking.
"""

import asyncio
import io
import json
import zipfile
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from api.v1.router import require_v1_auth, v1_router
from application.errors import ResourceNotFoundError
from application.principal import Principal
from application.workspaces import resolve_workspace_scope
from database.database import get_session
from database.models.flashcard_model import FlashcardStore
from database.models.pad_model import PadStore
from database.models.user_model import UserStore
from database.models.version_model import PadVersion
from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore
from dependencies import require_auth
from routers.ai.rag import router as rag_router
from routers.pad_router import pad_router

ALICE, BOB, OUTSIDER = uuid4(), uuid4(), uuid4()
WS_A, WS_B = uuid4(), uuid4()
PAD_A, PAD_B, PAD_BOB, PAD_LEGACY = uuid4(), uuid4(), uuid4(), uuid4()
TRASH_A, TRASH_B = uuid4(), uuid4()


def _loose_table(model):
    cols = ", ".join(f'"{c.name}"' for c in model.__table__.columns)
    return f"CREATE TABLE pad_ws.{model.__tablename__} ({cols})"


@pytest.fixture()
def env():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            for model in (UserStore, PadStore, FlashcardStore, PadVersion):
                await conn.execute(text(_loose_table(model)))
            for model in (WorkspaceStore, WorkspaceMemberStore):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(sync, checkfirst=True)
                )
            for uid, name in [(ALICE, "alice"), (BOB, "bob"), (OUTSIDER, "mallory")]:
                await conn.execute(text(
                    "INSERT INTO pad_ws.users (id, username, email, email_verified,"
                    " name, roles, folders, open_pads, active_workspace_id)"
                    " VALUES (:id, :u, :e, 1, :u, '[]', '[]', '[]', :ws)"
                ), {"id": uid.hex, "u": name, "e": f"{name}@example.test",
                    "ws": WS_A.hex if uid == ALICE else None})
            for ws_id, name, owner in [(WS_A, "Alpha", ALICE), (WS_B, "Beta", ALICE)]:
                await conn.execute(text(
                    "INSERT INTO pad_ws.workspaces (id, name, owner_id, is_default)"
                    " VALUES (:id, :n, :o, 0)"
                ), {"id": ws_id.hex, "n": name, "o": owner.hex})
            # Alice belongs to both; Bob only to Beta; Outsider to none.
            for ws_id, uid, role in [
                (WS_A, ALICE, "owner"), (WS_B, ALICE, "owner"), (WS_B, BOB, "editor"),
            ]:
                await conn.execute(text(
                    "INSERT INTO pad_ws.workspace_members (id, workspace_id, user_id, role)"
                    " VALUES (:id, :ws, :u, :r)"
                ), {"id": uuid4().hex, "ws": ws_id.hex, "u": uid.hex, "r": role})
            pads = [
                (PAD_A, ALICE, "Alpha needle", WS_A, None),
                (PAD_B, ALICE, "Beta needle", WS_B, None),
                (PAD_BOB, BOB, "Bob beta needle", WS_B, None),
                (PAD_LEGACY, ALICE, "Legacy needle", None, None),
                (TRASH_A, ALICE, "Trash alpha", WS_A, "2026-12-16 00:00:00"),
                (TRASH_B, ALICE, "Trash beta", WS_B, "2026-12-16 00:00:00"),
            ]
            for pid, owner, title, ws_id, deleted in pads:
                await conn.execute(text(
                    "INSERT INTO pad_ws.pads (id, owner_id, display_name, data,"
                    " sharing_policy, pad_type, is_scratch, tags, workspace_id,"
                    " created_at, updated_at, deleted_at)"
                    " VALUES (:id, :o, :t, :d, 'private', 'document', 0, '[]',"
                    " :ws, '2026-12-16 00:00:00', '2026-12-16 00:00:00', :del)"
                ), {"id": pid.hex, "o": owner.hex, "t": title,
                    "d": json.dumps({"content": f"needle in {title}",
                                     "format": "markdown"}),
                    "ws": ws_id.hex if ws_id else None, "del": deleted})
            for pid, question in [(PAD_A, "card alpha?"), (PAD_B, "card beta?")]:
                await conn.execute(text(
                    "INSERT INTO pad_ws.flashcards (id, owner_id, pad_id, question,"
                    " answer, dedupe_key, due_day, state)"
                    " VALUES (:id, :o, :p, :q, 'a', :k, 0, 'new')"
                ), {"id": uuid4().hex, "o": ALICE.hex, "p": pid.hex,
                    "q": question, "k": uuid4().hex})

    asyncio.run(setup())
    state = {"user": ALICE}
    app = FastAPI()
    app.include_router(pad_router, prefix="/api/pad")
    app.include_router(rag_router, prefix="/api/ai")
    app.include_router(v1_router)

    async def override_session():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(
        id=state["user"], username="x", email="x@example.test"
    )
    app.dependency_overrides[require_v1_auth] = lambda: Principal(
        id=state["user"], auth_type="session",
        scopes=frozenset({"me:read", "pads:read", "search:read"}),
    )
    with TestClient(app) as client:
        yield client, factory, state


def test_resolve_workspace_scope_gate(env):
    _client, factory, _state = env

    async def check():
        async with factory() as session:
            assert await resolve_workspace_scope(session, ALICE, None) is None
            assert await resolve_workspace_scope(session, ALICE, WS_A) == WS_A
            assert await resolve_workspace_scope(session, BOB, WS_B) == WS_B
            for uid, ws_id in [(BOB, WS_A), (OUTSIDER, WS_A), (ALICE, uuid4())]:
                with pytest.raises(ResourceNotFoundError):
                    await resolve_workspace_scope(session, uid, ws_id)

    asyncio.run(check())


def test_scoped_export_and_trash(env):
    client, _factory, state = env
    # Unscoped export: every owned pad (legacy behaviour unchanged).
    archive = zipfile.ZipFile(io.BytesIO(client.get("/api/pad/export/zip").content))
    manifest = json.loads(archive.read("manifest.json"))
    assert {p["id"] for p in manifest["pads"]} == {
        str(p) for p in (PAD_A, PAD_B, PAD_LEGACY, TRASH_A, TRASH_B)
    }
    assert manifest["counts"]["flashcards"] == 2
    # Scoped to Alpha: only Alpha pads + their flashcards.
    resp = client.get(f"/api/pad/export/zip?workspace_id={WS_A}")
    assert resp.status_code == 200, resp.text
    archive = zipfile.ZipFile(io.BytesIO(resp.content))
    manifest = json.loads(archive.read("manifest.json"))
    assert {p["id"] for p in manifest["pads"]} == {str(PAD_A), str(TRASH_A)}
    cards = json.loads(archive.read("flashcards.json"))["cards"]
    assert [c["question"] for c in cards] == ["card alpha?"]
    # Trash scoped the same way.
    trash = client.get(f"/api/pad/trash?workspace_id={WS_A}").json()["pads"]
    assert [p["id"] for p in trash] == [str(TRASH_A)]
    assert len(client.get("/api/pad/trash").json()["pads"]) == 2
    # Bob is not in Alpha: 404, and nothing about Alpha leaks.
    state["user"] = BOB
    for path in (
        f"/api/pad/export/zip?workspace_id={WS_A}",
        f"/api/pad/trash?workspace_id={WS_A}",
        f"/api/pad/activity?workspace_id={WS_A}",
        f"/api/pad/search?q=needle&workspace_id={WS_A}",
        f"/api/pad/graph?workspace_id={WS_A}",
        f"/api/pad/previews?workspace_id={WS_A}",
        f"/api/pad/duplicates?workspace_id={WS_A}",
        f"/api/pad/cluster-suggestions?workspace_id={WS_A}",
        f"/api/ai/rag/indexable-list?workspace_id={WS_A}",
        f"/api/v1/pads?workspace_id={WS_A}",
        f"/api/v1/me?workspace_id={WS_A}",
        f"/api/v1/search?q=needle&workspace_id={WS_A}",
    ):
        resp = client.get(path)
        assert resp.status_code == 404, (path, resp.status_code, resp.text)
        assert "Alpha" not in resp.text
    for path, body in [
        ("/api/ai/rag/knn", {"query_embedding": [0.1, 0.2] + [0.0] * 766,
                             "workspace_id": str(WS_A)}),
        ("/api/ai/related-pads", {"pad_id": str(PAD_BOB),
                                  "workspace_id": str(WS_A)}),
    ]:
        resp = client.post(path, json=body)
        assert resp.status_code == 404, (path, resp.status_code, resp.text)


def test_mcp_list_workspaces_and_scope_rejection(env):
    _client, factory, _state = env
    from routers import mcp_router as mcp

    async def check():
        async with factory() as session:
            listed = await mcp._tool_list_workspaces({}, ALICE, session)
            by_name = {w["name"]: w for w in listed["workspaces"]}
            assert set(by_name) == {"Alpha", "Beta"}
            assert by_name["Alpha"]["active"] is True
            assert by_name["Beta"]["role"] == "owner"
            assert listed["active_workspace_id"] == str(WS_A)
            bob = await mcp._tool_list_workspaces({}, BOB, session)
            assert [w["name"] for w in bob["workspaces"]] == ["Beta"]
            assert bob["workspaces"][0]["role"] == "editor"
            # Scoped tools reject a non-member workspace (and garbage)
            # before any pad query runs.
            for handler, args in [
                (mcp._tool_list_pads, {"workspace_id": str(WS_A)}),
                (mcp._tool_list_recent, {"workspace_id": str(WS_A)}),
                (mcp._tool_workspace_overview, {"workspace_id": str(WS_A)}),
                (mcp._tool_search_pads,
                 {"query": "needle", "workspace_id": str(WS_A)}),
                (mcp._tool_similar_pads,
                 {"pad_id": str(PAD_BOB), "workspace_id": str(WS_A)}),
                (mcp._tool_list_pads, {"workspace_id": "not-a-uuid"}),
            ]:
                with pytest.raises(ValueError, match="workspace not found"):
                    await handler(args, BOB, session)

    asyncio.run(check())
    # Argument validation: workspace_id is a bounded string when present.
    assert mcp._valid_tool_arguments("list_workspaces", {})
    assert not mcp._valid_tool_arguments("list_workspaces", {"x": 1})
    assert mcp._valid_tool_arguments("list_pads", {"workspace_id": str(WS_A)})
    assert not mcp._valid_tool_arguments("list_pads", {"workspace_id": 42})
    assert not mcp._valid_tool_arguments(
        "search_pads", {"query": "x", "workspace_id": "y" * 65}
    )
    assert mcp._valid_tool_arguments("workspace_overview", {})
    assert not mcp._valid_tool_arguments("workspace_overview", {"nope": 1})
    # The new tool is a read tool with a handler and a schema.
    assert "list_workspaces" in mcp._READ_TOOLS
    assert set(mcp._TOOL_HANDLERS) == {t["name"] for t in mcp._TOOLS}
    for name in ("search_pads", "list_pads", "list_recent",
                 "workspace_overview", "similar_pads"):
        tool = next(t for t in mcp._TOOLS if t["name"] == name)
        assert "workspace_id" in tool["inputSchema"]["properties"], name


@pytest.mark.integration
async def test_scoped_reads_isolate_workspaces(integration_session):
    """Positive isolation on real PostgreSQL (readable_filter is PG-only)."""
    from application.pads import PadQueryService
    from database.models.embedding_model import PadEmbedding
    from routers import mcp_router as mcp

    owner, outsider = uuid4(), uuid4()
    ws_a, ws_b = uuid4(), uuid4()
    pad_a, pad_b, pad_legacy = uuid4(), uuid4(), uuid4()
    for uid, name in [(owner, "ws62owner"), (outsider, "ws62outsider")]:
        integration_session.add(UserStore(
            id=uid, username=f"{name}-{uid.hex[:8]}",
            email=f"{name}-{uid.hex[:8]}@example.test",
        ))
    for ws_id, name in [(ws_a, "Ws62 A"), (ws_b, "Ws62 B")]:
        integration_session.add(WorkspaceStore(
            id=ws_id, name=name, owner_id=owner, is_default=False,
        ))
    await integration_session.flush()
    for ws_id in (ws_a, ws_b):
        integration_session.add(WorkspaceMemberStore(
            workspace_id=ws_id, user_id=owner, role="owner",
        ))
    await integration_session.flush()
    for pid, title, ws_id in [
        (pad_a, "Ws62 alpha needle", ws_a),
        (pad_b, "Ws62 beta needle", ws_b),
        (pad_legacy, "Ws62 legacy needle", None),
    ]:
        integration_session.add(PadStore(
            id=pid, owner_id=owner, display_name=title,
            data={"content": "ws62 needle", "format": "markdown"},
            sharing_policy="private", whitelist=[], pad_type="document",
            tags=[], workspace_id=ws_id,
        ))
    await integration_session.flush()
    for pid, title, _ws_id in [
        (pad_a, "Ws62 alpha needle", ws_a),
        (pad_b, "Ws62 beta needle", ws_b),
        (pad_legacy, "Ws62 legacy needle", None),
    ]:
        integration_session.add(PadEmbedding(
            pad_id=pid, chunk_index=0, chunk_text=f"chunk {title}",
            embedding_vec=[0.1, 0.2, 0.3] + [0.0] * 765,
        ))
    await integration_session.commit()
    mine = {pad_a, pad_b, pad_legacy}

    query = PadQueryService(integration_session)
    # Unscoped: unchanged legacy behaviour (all readable pads).
    listed = await query.list_accessible_stores(owner)
    assert {p.id for p in listed} & mine == mine
    # Scoped to A: only A's pad, in list and in search.
    listed = await query.list_accessible_stores(owner, workspace_id=ws_a)
    assert {p.id for p in listed} & mine == {pad_a}
    results = await query.search(owner, "ws62 needle", workspace_id=ws_a)
    assert {UUID(r["pad_id"]) for r in results} & mine == {pad_a}
    results = await query.search(owner, "ws62 needle")
    assert {UUID(r["pad_id"]) for r in results} & mine == mine
    # RAG chunks scoped the same way, on the pgvector KNN path and on
    # its streamed fallback (#26: both read embedding_vec; the old
    # get_all_for_owner loader they replace is gone).
    probe = [0.1, 0.2, 0.3] + [0.0] * 765
    rows = await PadEmbedding.knn(
        integration_session, owner, probe, 50, workspace_id=ws_b)
    assert {r.pad_id for r in rows} & mine == {pad_b}
    rows = await PadEmbedding.knn(integration_session, owner, probe, 50)
    assert {r.pad_id for r in rows} & mine == mine
    rows = [r async for r in PadEmbedding.stream_for_owner(
        integration_session, owner, ws_b)]
    assert {r.pad_id for r in rows} & mine == {pad_b}
    rows = [r async for r in PadEmbedding.stream_for_owner(
        integration_session, owner)]
    assert {r.pad_id for r in rows} & mine == mine
    # MCP read tools scoped; unscoped unchanged.
    listed = await mcp._tool_list_pads(
        {"workspace_id": str(ws_a), "limit": 100}, owner, integration_session
    )
    assert {UUID(p["pad_id"]) for p in listed["pads"]} & mine == {pad_a}
    recent = await mcp._tool_list_recent(
        {"workspace_id": str(ws_b), "limit": 100}, owner, integration_session
    )
    assert {UUID(p["pad_id"]) for p in recent["pads"]} & mine == {pad_b}
    overview = await mcp._tool_workspace_overview(
        {"workspace_id": str(ws_a)}, owner, integration_session
    )
    assert overview["total_pads"] >= 1
    found = await mcp._tool_search_pads(
        {"query": "ws62 needle", "workspace_id": str(ws_a), "top_k": 20},
        owner, integration_session,
    )
    assert {UUID(r["pad_id"]) for r in found["results"]} & mine <= {pad_a}
    # A non-member scope raises instead of returning anything.
    with pytest.raises(ResourceNotFoundError):
        await resolve_workspace_scope(integration_session, outsider, ws_a)
    with pytest.raises(ValueError, match="workspace not found"):
        await mcp._tool_list_pads(
            {"workspace_id": str(ws_a)}, outsider, integration_session
        )
