"""Multi-workspace strict lot (issue #62): one pad = one workspace.

Decision (Guilhem, 2026-12-16): a pad is never shared between
workspaces. This file proves the strict contract on two layers, like
lots 1-2:

* SQLite harness (always runs): creation-workspace resolution
  (explicit/active/default/bound, viewer 403, non-member 404),
  bound-scope gate, workspace pad-listing leak fix, workspace
  deletion re-homing pads to the owner's default + revoking bound
  credentials, trashed-pad move 404, member-removal active fallback,
  MCP bound scope + argument validation, pad serialization.
* Integration test (real PostgreSQL): PadWriteService creation and
  move, workspace-bound MCP key and API token end to end (confined
  reads/writes, membership loss kills the credential, viewer
  downgrade drops write), because ARRAY/JSONB columns cannot bind
  on SQLite.
"""

import asyncio
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from application.errors import PermissionDeniedError, ResourceNotFoundError
from application.workspaces import (
    resolve_bound_scope,
    resolve_creation_workspace,
)
from database.database import get_session
from database.models.agent_proposal_model import AgentWriteProposalStore
from database.models.audit_event_model import AuditEventStore
from database.models.pad_member_model import PadMemberStore
from database.models.sharing_model import FolderMemberStore, ShareLinkStore
from database.models.api_token_model import ApiTokenStore
from database.models.mcp_api_key_model import McpApiKey
from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore
from database.pad_serialization import serialize_pad
from dependencies import require_auth
from routers.workspaces_router import workspaces_router

ALICE, BOB, CAROL, OUTSIDER = uuid4(), uuid4(), uuid4(), uuid4()
PAD_A, PAD_PUBLIC, PAD_TRASH = uuid4(), uuid4(), uuid4()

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
    "ingested_at DATETIME, created_via VARCHAR(20), preview_prefix TEXT, preview_image_md TEXT, preview_image_html TEXT, preview_computed BOOLEAN, wikilinks TEXT, wikilinks_computed BOOLEAN, content_terms TEXT, content_terms_computed BOOLEAN, deleted_at DATETIME, workspace_id CHAR(32), verified_by_id CHAR(32), verified_by_name VARCHAR, verified_at DATETIME, verification_expires_at DATETIME, verified_version_id CHAR(32), verification_stale_at DATETIME, inbox_captured BOOLEAN, inbox_triaged_at DATETIME, inbox_proposal_id CHAR(32)"
)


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
            await conn.execute(text(f"CREATE TABLE pad_ws.users ({USER_COLS})"))
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({PAD_COLS})"))
            for model in (McpApiKey, ApiTokenStore, PadMemberStore, FolderMemberStore, ShareLinkStore, AgentWriteProposalStore, AuditEventStore):
                await conn.execute(text(_loose_table(model)))
            for uid, name in [(ALICE, "alice"), (BOB, "bob"),
                              (CAROL, "carol"), (OUTSIDER, "mallory")]:
                await conn.execute(text(
                    "INSERT INTO pad_ws.users (id, username, email, email_verified, name, roles, folders, open_pads) "
                    "VALUES (:id, :u, :e, 1, :u, '[]', '[]', '[]')"
                ), {"id": uid.hex, "u": name, "e": f"{name}@example.test"})
            pads = [
                (PAD_A, ALICE, "Alice private", "private", None),
                (PAD_PUBLIC, ALICE, "Alice public", "public", None),
                (PAD_TRASH, ALICE, "Alice trash", "private", "2026-12-16 00:00:00"),
            ]
            for pid, owner, title, policy, deleted in pads:
                await conn.execute(text(
                    "INSERT INTO pad_ws.pads (id, owner_id, display_name, data, "
                    "sharing_policy, pad_type, updated_at, deleted_at) "
                    "VALUES (:id, :o, :t, '{}', :pol, 'document', "
                    "'2026-12-16 00:00:00', :del)"
                ), {"id": pid.hex, "o": owner.hex, "t": title,
                    "pol": policy, "del": deleted})
            for model in (WorkspaceStore, WorkspaceMemberStore):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(sync, checkfirst=True)
                )

    asyncio.run(setup())
    state = {"user": ALICE}
    app = FastAPI()
    app.include_router(workspaces_router, prefix="/api/workspaces")

    async def override_session():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(
        id=state["user"], username="x", email="x@example.test"
    )
    with TestClient(app) as client:
        yield client, factory, state


def _create(client, name="Team"):
    resp = client.post("/api/workspaces", json={"name": name})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _default(client):
    rows = client.get("/api/workspaces").json()["workspaces"]
    return [w for w in rows if w["is_default"]][0]


def test_creation_resolution_matrix(env):
    client, factory, state = env
    default = _default(client)  # also backfills Alice's NULL pads
    team = _create(client, "Team")  # becomes Alice's active workspace
    client.post(f"/api/workspaces/{team['id']}/members",
                json={"user_id": str(BOB), "role": "viewer"})
    client.post(f"/api/workspaces/{team['id']}/members",
                json={"user_id": str(CAROL), "role": "editor"})
    team_id, default_id = UUID(team["id"]), UUID(default["id"])

    async def check():
        async with factory() as session:
            # Explicit editor/owner workspace wins.
            assert await resolve_creation_workspace(
                session, ALICE, team_id) == team_id
            assert await resolve_creation_workspace(
                session, CAROL, team_id) == team_id
            # Viewer in the target: 403, never a silent fallback.
            with pytest.raises(PermissionDeniedError):
                await resolve_creation_workspace(session, BOB, team_id)
            # Non-member and nonexistent are the same 404.
            for uid, ws in [(OUTSIDER, team_id), (ALICE, uuid4())]:
                with pytest.raises(ResourceNotFoundError):
                    await resolve_creation_workspace(session, uid, ws)
            # No explicit id: Alice's active workspace (Team).
            assert await resolve_creation_workspace(session, ALICE) == team_id
            # Bob's active is unset and he only views Team: his own
            # default workspace is created and used.
            bob_home = await resolve_creation_workspace(session, BOB)
            assert bob_home != team_id
            await session.commit()
            # Bound credential forces its workspace; conflict = 404.
            assert await resolve_creation_workspace(
                session, ALICE, None, bound=team_id) == team_id
            assert await resolve_creation_workspace(
                session, ALICE, team_id, bound=team_id) == team_id
            with pytest.raises(ResourceNotFoundError):
                await resolve_creation_workspace(
                    session, ALICE, default_id, bound=team_id)
            # Bound viewer cannot create through the bound workspace.
            with pytest.raises(PermissionDeniedError):
                await resolve_creation_workspace(session, BOB, None, bound=team_id)

    asyncio.run(check())


def test_bound_scope_gate(env):
    client, factory, _state = env
    team = _create(client, "Team")
    team_id = UUID(team["id"])

    async def check():
        async with factory() as session:
            # Unbound: optional scope unchanged.
            assert await resolve_bound_scope(session, ALICE, None, None) is None
            assert await resolve_bound_scope(
                session, ALICE, team_id, None) == team_id
            # Bound: absent means bound, same id ok, other id 404.
            assert await resolve_bound_scope(
                session, ALICE, None, team_id) == team_id
            assert await resolve_bound_scope(
                session, ALICE, team_id, team_id) == team_id
            with pytest.raises(ResourceNotFoundError):
                await resolve_bound_scope(session, ALICE, uuid4(), team_id)
            # Bound but no longer a member: 404, never widened.
            with pytest.raises(ResourceNotFoundError):
                await resolve_bound_scope(session, OUTSIDER, None, team_id)

    asyncio.run(check())


def test_workspace_pad_listing_does_not_leak(env):
    client, _factory, state = env
    _default(client)
    team = _create(client, "Team")
    for pid in (PAD_A, PAD_PUBLIC):
        assert client.post(
            f"/api/workspaces/{team['id']}/pads/{pid}").status_code == 200
    client.post(f"/api/workspaces/{team['id']}/members",
                json={"user_id": str(BOB), "role": "viewer"})
    # Owner lists both of her pads in the workspace.
    mine = client.get(f"/api/workspaces/{team['id']}/pads").json()["pads"]
    assert {p["id"] for p in mine} == {str(PAD_A), str(PAD_PUBLIC)}
    # A viewer member does not learn the private pad exists: only
    # the public pad is listed, membership is not a read grant.
    state["user"] = BOB
    theirs = client.get(f"/api/workspaces/{team['id']}/pads")
    assert theirs.status_code == 200
    assert [p["id"] for p in theirs.json()["pads"]] == [str(PAD_PUBLIC)]
    assert "Alice private" not in theirs.text


def test_delete_workspace_rehomes_pads_and_revokes_bound_keys(env):
    client, factory, state = env
    default = _default(client)
    team = _create(client, "Team")
    assert client.post(
        f"/api/workspaces/{team['id']}/pads/{PAD_A}").status_code == 200
    # Bound MCP key + API token rows (raw, loose tables).
    key_id, token_id = uuid4(), uuid4()

    async def seed_credentials():
        async with factory() as session:
            await session.execute(text(
                "INSERT INTO pad_ws.mcp_api_keys (id, owner_id, public_id, "
                "secret_hash, scopes, workspace_id) VALUES "
                "(:id, :o, 'pub1', 'h', '[\"read\"]', :ws)"
            ), {"id": key_id.hex, "o": ALICE.hex, "ws": UUID(team["id"]).hex})
            await session.execute(text(
                "INSERT INTO pad_ws.api_tokens (id, user_id, name, "
                "token_prefix, token_hash, scopes, workspace_id) VALUES "
                "(:id, :o, 't', 'p1', 'h', '[\"pads:read\"]', :ws)"
            ), {"id": token_id.hex, "o": ALICE.hex, "ws": UUID(team["id"]).hex})
            await session.commit()

    asyncio.run(seed_credentials())
    assert client.delete(f"/api/workspaces/{team['id']}").status_code == 204

    async def check():
        async with factory() as session:
            pad_ws = (await session.execute(text(
                "SELECT workspace_id FROM pad_ws.pads WHERE id = :id"
            ), {"id": PAD_A.hex})).scalar_one()
            # Re-homed to Alice's default, never unassigned/deleted.
            assert UUID(pad_ws) == UUID(default["id"])
            for table, row_id in (("mcp_api_keys", key_id),
                                  ("api_tokens", token_id)):
                revoked = (await session.execute(text(
                    f"SELECT revoked_at FROM pad_ws.{table} WHERE id = :id"
                ), {"id": row_id.hex})).scalar_one()
                assert revoked is not None, table
            active = (await session.execute(text(
                "SELECT active_workspace_id FROM pad_ws.users WHERE id = :id"
            ), {"id": ALICE.hex})).scalar_one()
            assert UUID(active) == UUID(default["id"])

    asyncio.run(check())


def test_move_trashed_pad_404_and_member_removal_fallback(env):
    client, _factory, state = env
    default = _default(client)
    team = _create(client, "Team")
    # Trashed pads cannot be moved (same 404 as a foreign pad).
    assert client.post(
        f"/api/workspaces/{team['id']}/pads/{PAD_TRASH}").status_code == 404
    # Bob joins, activates Team, then leaves: active falls back to
    # his default workspace instead of NULL.
    client.post(f"/api/workspaces/{team['id']}/members",
                json={"user_id": str(BOB), "role": "editor"})
    state["user"] = BOB
    bob_default = _default(client)
    assert client.post(
        f"/api/workspaces/{team['id']}/activate").status_code == 200
    assert client.delete(
        f"/api/workspaces/{team['id']}/members/{BOB}").status_code == 204
    listed = client.get("/api/workspaces").json()
    assert listed["active_workspace_id"] == bob_default["id"]


def test_mcp_bound_scope_and_argument_validation(env):
    client, factory, _state = env
    team = _create(client, "Team")
    from routers import mcp_router as mcp

    async def check():
        async with factory() as session:
            team_id = UUID(team["id"])
            assert await mcp._workspace_scope(
                {}, ALICE, session, team_id) == team_id
            with pytest.raises(ValueError, match="workspace not found"):
                await mcp._workspace_scope(
                    {"workspace_id": str(uuid4())}, ALICE, session, team_id)
            with pytest.raises(ValueError, match="workspace not found"):
                await mcp._workspace_scope({}, OUTSIDER, session, team_id)
            listed = await mcp._tool_list_workspaces(
                {}, ALICE, session, bound_workspace_id=team_id)
            assert [w["workspace_id"] for w in listed["workspaces"]] == [team["id"]]

    asyncio.run(check())
    # write_note / organize_pad accept a bounded workspace_id.
    assert mcp._valid_tool_arguments("write_note", {
        "title": "t", "content": "c", "workspace_id": team["id"]})
    assert not mcp._valid_tool_arguments("write_note", {
        "title": "t", "content": "c", "workspace_id": 42})
    assert mcp._valid_tool_arguments("organize_pad", {
        "pad_id": str(PAD_A), "expected_updated_at": "2026-12-16T00:00:00+00:00",
        "workspace_id": team["id"]})
    for name in ("write_note", "organize_pad"):
        tool = next(t for t in mcp._TOOLS if t["name"] == name)
        assert "workspace_id" in tool["inputSchema"]["properties"], name


def test_serialize_pad_carries_workspace_id():
    pad = SimpleNamespace(
        id=PAD_A, owner_id=ALICE, display_name="P", workspace_id=uuid4())
    out = serialize_pad(pad)
    assert out["workspace_id"] == str(pad.workspace_id)
    pad.workspace_id = None
    assert serialize_pad(pad)["workspace_id"] is None


@pytest.mark.integration
async def test_strict_creation_move_and_bound_credentials(integration_session):
    """Real PostgreSQL: creation/move assignment + bound MCP key and
    API token confinement end to end."""
    from application.api_tokens import ApiTokenService
    from application.pad_writes import PadWriteService
    from application.pads import PadQueryService
    from application.principal import Principal
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from routers import mcp_router as mcp
    from services.mcp_api_key_service import (
        create_api_key,
        verify_api_key_principal,
    )

    suffix = uuid4().hex[:8]
    owner, viewer = uuid4(), uuid4()
    ws_a, ws_b = uuid4(), uuid4()
    for uid, name in [(owner, "strictowner"), (viewer, "strictviewer")]:
        integration_session.add(UserStore(
            id=uid, username=f"{name}-{suffix}",
            email=f"{name}-{suffix}@example.test",
        ))
    for ws_id, name in [(ws_a, "Strict A"), (ws_b, "Strict B")]:
        integration_session.add(WorkspaceStore(
            id=ws_id, name=f"{name} {suffix}", owner_id=owner,
            is_default=False,
        ))
    await integration_session.flush()
    for ws_id, uid, role in [
        (ws_a, owner, "owner"), (ws_b, owner, "owner"),
        (ws_a, viewer, "viewer"),
    ]:
        integration_session.add(WorkspaceMemberStore(
            workspace_id=ws_id, user_id=uid, role=role))
    await integration_session.commit()

    writes = PadWriteService(integration_session)
    me = Principal(id=owner)
    # Explicit home, then active home, then bound home.
    pad_a, _ = await writes.create_pad(
        me, display_name=f"Strict alpha {suffix}", pad_type="document",
        content="alpha needle", workspace_id=ws_a)
    assert pad_a["workspace_id"] == str(ws_a)
    user_row = await UserStore.get_by_id(integration_session, owner)
    user_row.active_workspace_id = ws_b
    await integration_session.commit()
    pad_b, _ = await writes.create_pad(
        me, display_name=f"Strict beta {suffix}", pad_type="document",
        content="beta needle")
    assert pad_b["workspace_id"] == str(ws_b)
    bound = Principal(id=owner, auth_type="api_token",
                      scopes=frozenset({"pads:write"}), workspace_id=ws_a)
    pad_bound, _ = await writes.create_pad(
        bound, display_name=f"Strict bound {suffix}", pad_type="document",
        content="bound needle")
    assert pad_bound["workspace_id"] == str(ws_a)
    # Bound creation into another workspace: indistinguishable 404.
    with pytest.raises(ResourceNotFoundError):
        await writes.create_pad(
            bound, display_name="nope", pad_type="document",
            content="x", workspace_id=ws_b)
    # Viewer explicit creation: 403. Non-member: 404.
    with pytest.raises(PermissionDeniedError):
        await writes.create_pad(
            Principal(id=viewer), display_name="nope",
            pad_type="document", content="x", workspace_id=ws_a)
    with pytest.raises(ResourceNotFoundError):
        await writes.create_pad(
            Principal(id=viewer), display_name="nope",
            pad_type="document", content="x", workspace_id=ws_b)

    # Move: owner moves pad_b into A (single home changes); bound
    # credential cannot move it back out; non-owner cannot move.
    row_b = await integration_session.get(PadStore, UUID(pad_b["id"]))
    moved, _ = await writes.update_metadata(
        me, row_b.id, {"workspace_id": str(ws_a)}, row_b.updated_at)
    assert moved["workspace_id"] == str(ws_a)
    row_b = await integration_session.get(PadStore, UUID(pad_b["id"]))
    assert row_b.workspace_id == ws_a
    with pytest.raises(ResourceNotFoundError):
        await writes.update_metadata(
            bound, row_b.id, {"workspace_id": str(ws_b)}, row_b.updated_at)
    with pytest.raises(ResourceNotFoundError):
        await writes.update_metadata(
            Principal(id=viewer), row_b.id,
            {"workspace_id": str(ws_a)}, row_b.updated_at)

    # Bound read confinement through the query service.
    query = PadQueryService(integration_session)
    with pytest.raises(ResourceNotFoundError):
        await query.get_pad(UUID(pad_a["id"]), owner, ws_b)
    scoped = await query.list_pads(owner, ws_a)
    assert {p["id"] for p in scoped} >= {pad_a["id"], pad_b["id"]}
    assert all(p["workspace_id"] == str(ws_a) for p in scoped
               if p["id"] in {pad_a["id"], pad_b["id"]})

    # Bound MCP key: minted for A, confined everywhere, dies with
    # membership, write scope drops on viewer downgrade.
    raw_key, key_row = await create_api_key(
        integration_session, owner, name=f"strict-{suffix}",
        scopes=("read", "write"), workspace_id=ws_a)
    principal = await verify_api_key_principal(integration_session, raw_key)
    assert principal is not None
    assert principal.workspace_id == ws_a
    assert principal.scopes == frozenset({"read", "write"})
    listed = await mcp._tool_list_pads(
        {"limit": 100}, owner, integration_session,
        bound_workspace_id=principal.workspace_id)
    listed_ids = {p["pad_id"] for p in listed["pads"]}
    assert pad_a["id"] in listed_ids
    assert all(p["workspace_id"] == str(ws_a) for p in listed["pads"])
    with pytest.raises(ValueError, match="pad not found"):
        # pad_b now lives in A; use a fresh B pad for the denial.
        pad_b2, _ = await writes.create_pad(
            me, display_name=f"Strict beta2 {suffix}",
            pad_type="document", content="beta2", workspace_id=ws_b)
        await mcp._tool_read_pad(
            {"pad_id": pad_b2["id"]}, owner, integration_session,
            bound_workspace_id=ws_a)
    # Viewer cannot mint a write key bound to A; non-member neither.
    with pytest.raises(ValueError):
        await create_api_key(
            integration_session, viewer, scopes=("read", "write"),
            workspace_id=ws_a)
    with pytest.raises(ValueError):
        await create_api_key(
            integration_session, viewer, scopes=("read",),
            workspace_id=ws_b)

    # Bound API token: same confinement via Principal.workspace_id.
    token_row, raw_token = await ApiTokenService(integration_session).create(
        me, name=f"strict-{suffix}", scopes=["pads:read", "pads:write"],
        expires_in_days=30, workspace_id=ws_a)
    assert token_row.workspace_id == ws_a
    auth = await ApiTokenService(integration_session).authenticate(raw_token)
    assert auth is not None and auth.workspace_id == ws_a

    # Downgrade owner to viewer in A: write scopes drop, read stays.
    from sqlalchemy import select as sa_select

    member = (await integration_session.execute(
        sa_select(WorkspaceMemberStore).where(
            WorkspaceMemberStore.workspace_id == ws_a,
            WorkspaceMemberStore.user_id == owner,
        )
    )).scalar_one()
    member.role = "viewer"
    await integration_session.commit()
    principal = await verify_api_key_principal(integration_session, raw_key)
    assert principal is not None and principal.scopes == frozenset({"read"})
    auth = await ApiTokenService(integration_session).authenticate(raw_token)
    assert auth is not None and auth.scopes == frozenset({"pads:read"})

    # Membership removal kills both bound credentials outright.
    await integration_session.delete(member)
    await integration_session.commit()
    assert await verify_api_key_principal(
        integration_session, raw_key) is None
    assert await ApiTokenService(
        integration_session).authenticate(raw_token) is None
