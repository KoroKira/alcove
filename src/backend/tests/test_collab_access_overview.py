"""Workspace access page, read-only (collaboration lot 1, tranche 0).

The overview must be exact against the effective-rights matrix
(direct override > folder inheritance > legacy, expiry, public cap)
and must leak nothing: a pad that is not shared with the caller never
appears (not even as a count), other grantees and guest links stay
behind the share boundary, agents are governance metadata only for a
workspace admin/owner (own agents otherwise), and no token material
(hash, prefix, public id) is ever returned. Non-members get 404.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from application.authorization import PadAction, authorize
from database.database import get_session
from database.models.api_token_model import ApiTokenStore
from database.models.audit_event_model import AuditEventStore
from database.models.mcp_api_key_model import McpApiKey
from database.models.pad_member_model import PadMemberStore
from database.models.pad_model import PadStore
from database.models.sharing_model import FolderMemberStore, ShareLinkStore
from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore
from dependencies import require_auth
from routers.workspaces_router import workspaces_router

ALICE, BOB, CAROL, DAVE, ERIN = (uuid4() for _ in range(5))
WS = uuid4()
PAD_SHARED, PAD_BOB_PRIVATE, PAD_BOB_SHARED, PAD_PUBLIC = (uuid4() for _ in range(4))
FUTURE = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
PAST = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
NOW = datetime.now(timezone.utc).isoformat()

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
    "wikilinks TEXT, wikilinks_computed BOOLEAN, content_terms TEXT, "
    "content_terms_computed BOOLEAN, deleted_at DATETIME, workspace_id CHAR(32), verified_by_id CHAR(32), verified_by_name VARCHAR, verified_at DATETIME, verification_expires_at DATETIME, verified_version_id CHAR(32), verification_stale_at DATETIME, inbox_captured BOOLEAN, inbox_triaged_at DATETIME, inbox_proposal_id CHAR(32)"
)


async def _insert(conn, table, **values):
    cols = ", ".join(values)
    binds = ", ".join(f":{c}" for c in values)
    await conn.execute(
        text(f"INSERT INTO pad_ws.{table} ({cols}) VALUES ({binds})"), values)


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
            for model in (WorkspaceStore, WorkspaceMemberStore, McpApiKey,
                          ApiTokenStore, PadMemberStore, FolderMemberStore,
                          ShareLinkStore, AuditEventStore):
                cols = ", ".join(f'"{c.name}"' for c in model.__table__.columns)
                await conn.execute(text(
                    f"CREATE TABLE pad_ws.{model.__tablename__} ({cols})"))
            for uid, name in [(ALICE, "alice"), (BOB, "bob"), (CAROL, "carol"),
                              (DAVE, "dave"), (ERIN, "erin")]:
                await _insert(
                    conn, "users", id=uid.hex, username=name,
                    email=f"{name}@example.test", email_verified=1, name=name,
                    roles="[]", folders="[]", open_pads="[]",
                    created_at=NOW, updated_at=NOW)
            await _insert(conn, "workspaces", id=WS.hex, name="Team",
                          description=None, owner_id=ALICE.hex, is_default=0,
                          created_at=NOW, updated_at=NOW)
            for uid, role in [(ALICE, "owner"), (BOB, "editor"),
                              (CAROL, "viewer")]:
                await _insert(conn, "workspace_members", id=uuid4().hex,
                              workspace_id=WS.hex, user_id=uid.hex, role=role,
                              created_at=NOW, updated_at=NOW)
            pads = [
                (PAD_SHARED, ALICE, "Shared plan", "whitelist", "Projet"),
                (PAD_BOB_PRIVATE, BOB, "Bob secret diary", "private", None),
                (PAD_BOB_SHARED, BOB, "Bob shared notes", "whitelist", None),
                (PAD_PUBLIC, ALICE, "Public page", "public", None),
            ]
            for pid, owner, title, policy, folder in pads:
                await _insert(
                    conn, "pads", id=pid.hex, owner_id=owner.hex,
                    display_name=title, data="{}", sharing_policy=policy,
                    whitelist="[]", pad_type="document", tags="[]",
                    folder=folder, workspace_id=WS.hex,
                    created_at=NOW, updated_at=NOW)
            # Direct grants: bob editor (journalised, granted by alice),
            # carol viewer overriding her folder editor grant, dave
            # expired editor (grants nothing).
            bob_grant = uuid4()
            await _insert(conn, "pad_members", id=bob_grant.hex,
                          pad_id=PAD_SHARED.hex, user_id=BOB.hex,
                          role="editor", expires_at=FUTURE,
                          created_at=NOW, updated_at=NOW)
            await _insert(conn, "pad_members", id=uuid4().hex,
                          pad_id=PAD_SHARED.hex, user_id=CAROL.hex,
                          role="viewer", expires_at=None,
                          created_at=NOW, updated_at=NOW)
            await _insert(conn, "pad_members", id=uuid4().hex,
                          pad_id=PAD_SHARED.hex, user_id=DAVE.hex,
                          role="editor", expires_at=PAST,
                          created_at=NOW, updated_at=NOW)
            await _insert(conn, "audit_events", id=uuid4().hex,
                          actor_user_id=ALICE.hex,
                          action="pad.member.upserted",
                          resource_type="pad_member",
                          resource_id=bob_grant.hex, metadata="{}",
                          created_at=NOW, updated_at=NOW)
            # Folder inheritance on Alice/Projet: carol editor (lowered
            # by her direct viewer grant), erin commenter (not a
            # workspace member, still an effective grantee).
            for uid, role in [(CAROL, "editor"), (ERIN, "commenter")]:
                await _insert(conn, "folder_members", id=uuid4().hex,
                              owner_id=ALICE.hex, folder="Projet",
                              user_id=uid.hex, role=role, expires_at=None,
                              created_at=NOW, updated_at=NOW)
            # Bob's shared pad: alice viewer, carol editor.
            for uid, role in [(ALICE, "viewer"), (CAROL, "editor")]:
                await _insert(conn, "pad_members", id=uuid4().hex,
                              pad_id=PAD_BOB_SHARED.hex, user_id=uid.hex,
                              role=role, expires_at=None,
                              created_at=NOW, updated_at=NOW)
            # Public pad: bob editor grant, capped to comment in effect.
            await _insert(conn, "pad_members", id=uuid4().hex,
                          pad_id=PAD_PUBLIC.hex, user_id=BOB.hex,
                          role="editor", expires_at=None,
                          created_at=NOW, updated_at=NOW)
            # Guest links: active pad + folder links, one revoked, one
            # expired. Hashes must never surface.
            links = [
                (PAD_SHARED, None, "viewer", FUTURE, None, ALICE, "hash-active-pad"),
                (None, "Projet", "commenter", None, None, BOB, "hash-active-folder"),
                (PAD_SHARED, None, "viewer", FUTURE, NOW, ALICE, "hash-revoked"),
                (PAD_SHARED, None, "viewer", PAST, None, ALICE, "hash-expired"),
            ]
            for pad_id, folder, role, expires, revoked, creator, digest in links:
                await _insert(
                    conn, "share_links", id=uuid4().hex, owner_id=ALICE.hex,
                    pad_id=pad_id.hex if pad_id else None, folder=folder,
                    token_hash=digest, role=role, expires_at=expires,
                    revoked_at=revoked, created_by=creator.hex,
                    created_at=NOW, updated_at=NOW)
            # Agents bound to the workspace: bob MCP active, alice API
            # active, carol MCP revoked, alice MCP expired, dave API
            # unbound (not workspace access).
            await _insert(
                conn, "mcp_api_keys", id=uuid4().hex, owner_id=BOB.hex,
                public_id="pub-bob-secret", secret_hash="secret-bob",
                name="bob-agent", scopes='["read", "write"]',
                expires_at=FUTURE, revoked_at=None, workspace_id=WS.hex,
                require_approval=1, delegation_depth=1,
                delegated_from_id=uuid4().hex,
                daily_call_limit=100, daily_write_limit=10,
                daily_pad_limit=None, calls_today=0, writes_today=0,
                pads_today=0, allow_delegation=0,
                created_at=NOW, updated_at=NOW)
            await _insert(
                conn, "api_tokens", id=uuid4().hex, user_id=ALICE.hex,
                name="alice-token", token_prefix="pref-alice-secret",
                token_hash="secret-alice", scopes='["pads:read"]',
                expires_at=FUTURE, revoked_at=None, workspace_id=WS.hex,
                require_approval=0, delegation_depth=0,
                delegated_from_id=None, daily_call_limit=None,
                daily_write_limit=None, daily_pad_limit=None,
                calls_today=0, writes_today=0, pads_today=0,
                allow_delegation=0, created_at=NOW, updated_at=NOW)
            await _insert(
                conn, "mcp_api_keys", id=uuid4().hex, owner_id=CAROL.hex,
                public_id="pub-carol-secret", secret_hash="secret-carol",
                name="carol-revoked", scopes='["read"]', expires_at=FUTURE,
                revoked_at=NOW, workspace_id=WS.hex, require_approval=0,
                delegation_depth=0, delegated_from_id=None,
                calls_today=0, writes_today=0, pads_today=0,
                allow_delegation=0, created_at=NOW, updated_at=NOW)
            await _insert(
                conn, "api_tokens", id=uuid4().hex, user_id=DAVE.hex,
                name="dave-unbound", token_prefix="pref-dave-secret",
                token_hash="secret-dave", scopes='["pads:read"]',
                expires_at=FUTURE, revoked_at=None, workspace_id=None,
                require_approval=0, delegation_depth=0,
                delegated_from_id=None, calls_today=0, writes_today=0,
                pads_today=0, allow_delegation=0,
                created_at=NOW, updated_at=NOW)

    asyncio.run(setup())
    state = {"user": ALICE}
    app = FastAPI()
    app.include_router(workspaces_router, prefix="/api/workspaces")

    async def override_session():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(
        id=state["user"], username="x", email="x@example.test")
    with TestClient(app) as client:
        yield client, factory, state


def _access(client, **params):
    resp = client.get(f"/api/workspaces/{WS}/access", params=params)
    assert resp.status_code == 200, resp.text
    return resp


def _pad(body, pad_id):
    return next(p for p in body["pads"] if p["pad_id"] == str(pad_id))


def test_owner_sees_exact_effective_access_and_no_unshared_pad(env):
    client, _factory, _state = env
    resp = _access(client)
    body = resp.json()
    assert [m["username"] for m in body["members"]] == ["alice", "bob", "carol"]
    titles = [p["title"] for p in body["pads"]]
    # Bob's private pad is not shared with alice: absent, and no
    # hidden-pad count anywhere in the payload.
    assert "Bob secret diary" not in resp.text
    assert set(titles) == {"Shared plan", "Bob shared notes", "Public page"}

    shared = _pad(body, PAD_SHARED)
    assert shared["can_share"] is True
    by_user = {a["username"]: a for a in shared["access"]}
    assert by_user["alice"]["role"] == "owner"
    assert by_user["alice"]["source"] == "owner"
    assert by_user["bob"]["role"] == "editor"
    assert by_user["bob"]["source"] == "pad"
    assert by_user["bob"]["granted_by"]["username"] == "alice"
    assert by_user["bob"]["expires_at"] is not None
    # Direct viewer grant lowers the folder editor inheritance.
    assert by_user["carol"]["role"] == "viewer"
    assert by_user["carol"]["source"] == "pad"
    # Folder-only grantee, not a workspace member, still exact.
    assert by_user["erin"]["role"] == "commenter"
    assert by_user["erin"]["source"] == "folder"
    assert by_user["erin"]["folder"] == "Projet"
    # Expired grant: no effective access, reported inactive.
    assert "dave" not in by_user
    inactive = {a["username"]: a for a in shared["inactive_grants"]}
    assert inactive["dave"]["active"] is False

    # Only the active pad link; revoked/expired stay out, no hashes.
    assert [link["role"] for link in shared["links"]] == ["viewer"]
    assert shared["links"][0]["created_by"]["username"] == "alice"
    assert [link["target"]["folder"] for link in body["folder_links"]] == ["Projet"]
    assert body["folder_links"][0]["created_by"]["username"] == "bob"
    for secret in ("hash-active", "hash-revoked", "hash-expired",
                   "secret-bob", "secret-alice", "pub-bob", "pref-alice"):
        assert secret not in resp.text

    public = _pad(body, PAD_PUBLIC)
    public_access = {a["username"]: a for a in public["access"]}
    # Editor grant on a public pad effectively allows read + comment.
    assert public_access["bob"]["role"] == "commenter"
    assert public_access["bob"]["capped_by_public"] is True
    assert public_access[None]["source"] == "public"


def test_read_only_member_sees_only_own_access(env):
    client, _factory, state = env
    state["user"] = ALICE
    body = _access(client).json()
    bob_shared = _pad(body, PAD_BOB_SHARED)
    # Alice may read bob's pad but not share it: her own access is
    # explained, carol's editor grant and any link stay hidden.
    assert bob_shared["can_share"] is False
    assert bob_shared["my_access"]["role"] == "viewer"
    assert bob_shared["my_access"]["source"] == "pad"
    assert bob_shared["access"] is None
    assert bob_shared["links"] is None
    assert "carol" not in json.dumps(bob_shared)


def test_plain_member_agents_are_own_only_admin_sees_governance(env):
    client, _factory, state = env
    body = _access(client).json()  # alice, workspace owner
    assert {a["name"] for a in body["agents"]} == {"bob-agent", "alice-token"}
    bob_agent = next(a for a in body["agents"] if a["name"] == "bob-agent")
    assert bob_agent["owner"]["username"] == "bob"
    assert bob_agent["require_approval"] is True
    assert bob_agent["delegated"] is True
    assert bob_agent["delegation_depth"] == 1

    state["user"] = BOB  # workspace editor, not admin
    body = _access(client).json()
    assert [a["name"] for a in body["agents"]] == ["bob-agent"]
    # Bob owns his private pad: he sees it, with himself as owner.
    private = _pad(body, PAD_BOB_PRIVATE)
    assert private["my_access"]["role"] == "owner"

    state["user"] = CAROL  # workspace viewer; her agent is revoked
    body = _access(client).json()
    assert body["agents"] == []


def test_non_member_and_unknown_workspace_are_both_404(env):
    client, _factory, state = env
    state["user"] = DAVE
    assert client.get(f"/api/workspaces/{WS}/access").status_code == 404
    state["user"] = ALICE
    assert client.get(f"/api/workspaces/{uuid4()}/access").status_code == 404


def test_pagination_is_bounded(env):
    client, _factory, _state = env
    body = _access(client, pads_limit=2).json()
    assert len(body["pads"]) == 2
    assert body["pads_has_more"] is True
    body = _access(client, pads_limit=2, pads_offset=2).json()
    assert len(body["pads"]) == 1
    assert body["pads_has_more"] is False


def test_overview_roles_match_authorize_matrix(env):
    """Exactitude: every reported effective role allows exactly the
    actions authorize() allows for that person on that pad."""
    client, factory, _state = env
    body = _access(client).json()
    shared = _pad(body, PAD_SHARED)

    async def check():
        async with factory() as session:
            pad = await session.get(PadStore, PAD_SHARED)
            for entry in shared["access"]:
                principal = SimpleNamespace(id=entry["user_id"])
                for action in PadAction:
                    allowed = await authorize(session, principal, pad, action)
                    rank = {"viewer": 1, "commenter": 2, "editor": 3,
                            "admin": 4, "owner": 5}[entry["role"]]
                    minimum = {"read": 1, "comment": 2, "write": 3,
                               "share": 4, "delete": 5}[action.value]
                    assert allowed is (rank >= minimum), (
                        entry["username"], action, entry["role"])

    asyncio.run(check())


@pytest.mark.integration
async def test_access_overview_on_real_postgresql(integration_session):
    """Production branch: readable_filter (PG ``= ANY``) drives the pad
    list, so a member's unshared pad stays invisible to the workspace
    owner and a legacy-whitelist pad resolves through the matrix."""
    from application.access_overview import workspace_access_overview
    from database.models.user_model import UserStore

    session = integration_session
    owner_id, member_id = uuid4(), uuid4()
    for uid, name in [(owner_id, "accowner"), (member_id, "accmember")]:
        session.add(UserStore(
            id=uid, username=f"{name}-{uid.hex[:8]}",
            email=f"{name}-{uid.hex[:8]}@example.test"))
    ws = WorkspaceStore(name="Accès PG", owner_id=owner_id, is_default=False)
    session.add(ws)
    await session.flush()
    owner_member = WorkspaceMemberStore(
        workspace_id=ws.id, user_id=owner_id, role="owner")
    session.add_all([
        owner_member,
        WorkspaceMemberStore(workspace_id=ws.id, user_id=member_id,
                             role="editor"),
    ])
    secret = PadStore(
        owner_id=member_id, display_name="Accès secret membre",
        data={"content": "x", "format": "markdown"},
        sharing_policy="private", whitelist=[], pad_type="document",
        workspace_id=ws.id)
    legacy = PadStore(
        owner_id=member_id, display_name="Accès legacy whitelist",
        data={"content": "x", "format": "markdown"},
        sharing_policy="whitelist", whitelist=[owner_id],
        pad_type="document", workspace_id=ws.id)
    session.add_all([secret, legacy])
    await session.commit()

    body = await workspace_access_overview(
        session, ws, owner_member, owner_id)
    titles = [p["title"] for p in body["pads"]]
    assert "Accès secret membre" not in titles
    legacy_entry = next(
        p for p in body["pads"] if p["title"] == "Accès legacy whitelist")
    assert legacy_entry["my_access"]["role"] == "editor"
    assert legacy_entry["my_access"]["source"] == "legacy_whitelist"
