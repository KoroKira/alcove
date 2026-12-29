"""Multi-workspace lot 1 (issue #62) against in-memory SQLite.

Real ORM models for workspaces/members; users/pads are loose raw
tables (Postgres-only columns) carrying every column the ORM selects,
as in test_notifications.py. Schema ``pad_ws`` is an attached
in-memory database.
"""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from database.database import get_session
from database.models.api_token_model import ApiTokenStore
from database.models.agent_proposal_model import AgentWriteProposalStore
from database.models.audit_event_model import AuditEventStore
from database.models.pad_member_model import PadMemberStore
from database.models.sharing_model import FolderMemberStore, ShareLinkStore
from database.models.mcp_api_key_model import McpApiKey
from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore
from dependencies import require_auth
from routers.workspaces_router import workspaces_router

ALICE, BOB, CAROL, OUTSIDER = uuid4(), uuid4(), uuid4(), uuid4()
PAD_A, PAD_B = uuid4(), uuid4()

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
            for uid, name in [(ALICE, "alice"), (BOB, "bob"), (CAROL, "carol"), (OUTSIDER, "mallory")]:
                await conn.execute(text(
                    "INSERT INTO pad_ws.users (id, username, email, email_verified, name, roles, folders, open_pads) "
                    "VALUES (:id, :u, :e, 1, :u, '[]', '[]', '[]')"
                ), {"id": uid.hex, "u": name, "e": f"{name}@example.test"})
            for pid, owner, title in [(PAD_A, ALICE, "Alice pad"), (PAD_B, BOB, "Bob pad")]:
                await conn.execute(text(
                    "INSERT INTO pad_ws.pads (id, owner_id, display_name, data, sharing_policy, pad_type, updated_at) "
                    "VALUES (:id, :o, :t, '{}', 'private', 'document', '2026-12-16 00:00:00')"
                ), {"id": pid.hex, "o": owner.hex, "t": title})
            for model in (WorkspaceStore, WorkspaceMemberStore):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(sync, checkfirst=True)
                )
            # Bound-credential tables (#62 strict) and the total
            # revocation cascade tables (collaboration lot 2): member
            # removal cuts grants, links, agents, proposals, journal.
            for model in (McpApiKey, ApiTokenStore, PadMemberStore, FolderMemberStore, ShareLinkStore, AgentWriteProposalStore, AuditEventStore):
                cols = ", ".join(f'"{c.name}"' for c in model.__table__.columns)
                await conn.execute(text(
                    f"CREATE TABLE pad_ws.{model.__tablename__} ({cols})"))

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


def test_default_workspace_backfills_legacy_pads(env):
    client, _factory, _state = env
    body = client.get("/api/workspaces").json()
    assert len(body["workspaces"]) == 1
    default = body["workspaces"][0]
    assert default["is_default"] is True and default["role"] == "owner"
    assert body["active_workspace_id"] == default["id"]
    pads = client.get(f"/api/workspaces/{default['id']}/pads").json()["pads"]
    assert [p["id"] for p in pads] == [str(PAD_A)]
    # Idempotent: a second list creates nothing new.
    assert len(client.get("/api/workspaces").json()["workspaces"]) == 1


def test_non_member_sees_nothing(env):
    client, _factory, state = env
    ws = _create(client, "Secret plans")
    client.post(f"/api/workspaces/{ws['id']}/pads/{PAD_A}")
    state["user"] = OUTSIDER
    listed = client.get("/api/workspaces").json()
    assert "Secret plans" not in str(listed)
    for method, path in [
        ("get", f"/api/workspaces/{ws['id']}"),
        ("patch", f"/api/workspaces/{ws['id']}"),
        ("delete", f"/api/workspaces/{ws['id']}"),
        ("post", f"/api/workspaces/{ws['id']}/activate"),
        ("get", f"/api/workspaces/{ws['id']}/members"),
        ("get", f"/api/workspaces/{ws['id']}/pads"),
        ("post", f"/api/workspaces/{ws['id']}/pads/{PAD_A}"),
    ]:
        resp = getattr(client, method)(path, json={"name": "x"}) if method == "patch" else getattr(client, method)(path)
        assert resp.status_code == 404, (method, path, resp.text)


def test_roles_and_member_management(env):
    client, _factory, state = env
    ws = _create(client)
    wid = ws["id"]
    # Owner adds an admin by email and a viewer by id.
    r = client.post(f"/api/workspaces/{wid}/members", json={"email": "bob@example.test", "role": "admin"})
    assert r.status_code == 201, r.text
    r = client.post(f"/api/workspaces/{wid}/members", json={"user_id": str(CAROL), "role": "viewer"})
    assert r.status_code == 201, r.text
    # Duplicate / unknown / owner-grant are refused.
    assert client.post(f"/api/workspaces/{wid}/members", json={"user_id": str(CAROL), "role": "viewer"}).status_code == 409
    assert client.post(f"/api/workspaces/{wid}/members", json={"email": "ghost@example.test", "role": "viewer"}).status_code == 404
    assert client.post(f"/api/workspaces/{wid}/members", json={"user_id": str(OUTSIDER), "role": "owner"}).status_code == 422
    members = client.get(f"/api/workspaces/{wid}/members").json()["members"]
    assert {(m["username"], m["role"]) for m in members} == {
        ("alice", "owner"), ("bob", "admin"), ("carol", "viewer"),
    }
    # Viewer: read-only.
    state["user"] = CAROL
    assert client.get(f"/api/workspaces/{wid}").status_code == 200
    assert client.patch(f"/api/workspaces/{wid}", json={"name": "Nope"}).status_code == 403
    assert client.post(f"/api/workspaces/{wid}/members", json={"user_id": str(OUTSIDER), "role": "viewer"}).status_code == 403
    assert client.post(f"/api/workspaces/{wid}/pads/{PAD_B}").status_code == 403
    # Admin: can rename and add editors, cannot grant admin or touch owner.
    state["user"] = BOB
    assert client.patch(f"/api/workspaces/{wid}", json={"name": "Renamed"}).json()["name"] == "Renamed"
    assert client.post(f"/api/workspaces/{wid}/members", json={"user_id": str(OUTSIDER), "role": "admin"}).status_code == 403
    assert client.patch(f"/api/workspaces/{wid}/members/{ALICE}", json={"role": "viewer"}).status_code == 409
    assert client.delete(f"/api/workspaces/{wid}/members/{ALICE}").status_code == 403
    # Owner promotes viewer to editor; editor can assign own pad.
    state["user"] = ALICE
    assert client.delete(f"/api/workspaces/{wid}/members/{ALICE}").status_code == 409
    assert client.patch(f"/api/workspaces/{wid}/members/{CAROL}", json={"role": "editor"}).status_code == 200
    # Carol owns no pad: assigning Alice's pad is a 404, not a leak.
    state["user"] = CAROL
    assert client.post(f"/api/workspaces/{wid}/pads/{PAD_A}").status_code == 404
    # Leaving works for non-owners and revokes access immediately.
    assert client.delete(f"/api/workspaces/{wid}/members/{CAROL}").status_code == 204
    assert client.get(f"/api/workspaces/{wid}").status_code == 404


def test_cross_workspace_pad_isolation_and_delete(env):
    client, factory, state = env
    client.get("/api/workspaces")  # default + legacy pad backfill
    ws1 = _create(client, "One")
    ws2 = _create(client, "Two")
    assert client.post(f"/api/workspaces/{ws1['id']}/pads/{PAD_A}").status_code == 200
    assert [p["id"] for p in client.get(f"/api/workspaces/{ws1['id']}/pads").json()["pads"]] == [str(PAD_A)]
    assert client.get(f"/api/workspaces/{ws2['id']}/pads").json()["pads"] == []
    # Bob cannot move Alice's pad into his own workspace.
    state["user"] = BOB
    bob_ws = _create(client, "Bob space")
    assert client.post(f"/api/workspaces/{bob_ws['id']}/pads/{PAD_A}").status_code == 404
    state["user"] = ALICE
    # Activate persists; default workspace cannot be deleted.
    assert client.post(f"/api/workspaces/{ws2['id']}/activate").json()["active_workspace_id"] == ws2["id"]
    assert client.get("/api/workspaces").json()["active_workspace_id"] == ws2["id"]
    default = [w for w in client.get("/api/workspaces").json()["workspaces"] if w["is_default"]][0]
    assert client.delete(f"/api/workspaces/{default['id']}").status_code == 409
    # Deleting a workspace re-homes its pads to the owner's default
    # workspace (#62 strict), never deletes or unassigns them.
    assert client.delete(f"/api/workspaces/{ws1['id']}").status_code == 204
    assert client.get(f"/api/workspaces/{ws1['id']}").status_code == 404

    async def pad_workspace():
        async with factory() as session:
            row = (await session.execute(text(
                "SELECT workspace_id FROM pad_ws.pads WHERE id = :id"
            ), {"id": PAD_A.hex})).first()
            return row[0] if row else "missing"

    from uuid import UUID
    assert UUID(asyncio.run(pad_workspace())) == UUID(default['id'])


def test_members_payload_flags_caller_and_description_clears(env):
    """Members UI lot: the list names the caller (leave vs remove,
    "(you)") and an explicit null description clears it while an
    absent field keeps it."""
    client, _factory, state = env
    ws = _create(client)
    wid = ws["id"]
    body = client.get(f"/api/workspaces/{wid}/members").json()
    assert body["current_user_id"] == str(ALICE)
    assert [m["user_id"] for m in body["members"]] == [str(ALICE)]

    r = client.patch(f"/api/workspaces/{wid}", json={"description": "Capteurs"})
    assert r.json()["description"] == "Capteurs"
    # Absent description: kept. Explicit null: cleared.
    r = client.patch(f"/api/workspaces/{wid}", json={"name": "Thermo"})
    assert r.json()["description"] == "Capteurs"
    r = client.patch(f"/api/workspaces/{wid}", json={"name": "Thermo", "description": None})
    assert r.json()["description"] is None
