"""Pad comments (issue #73): threads, mentions, permissions, resolve.

In-memory SQLite with schema ``pad_ws`` attached (same harness as
test_notifications): real comment/member/notification models, loose
users/pads tables carrying the columns the service selects.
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

import application.comments as comments_module
from database.database import get_session
from database.models.notification_model import (
    NotificationPreferenceStore,
    NotificationStore,
)
from database.models.pad_comment_model import PadCommentStore
from database.models.pad_member_model import PadMemberStore
from database.models.pad_model import PadStore
from dependencies import require_auth
from routers.comments_router import comments_router
from routers.notifications_router import notifications_router

OWNER = uuid4()
EDITOR = uuid4()
VIEWER = uuid4()
STRANGER = uuid4()
PAD_ID = uuid4()
PUBLIC_PAD_ID = uuid4()
PRIVATE_PAD_ID = uuid4()

USERS = {
    OWNER: ("ada", "Ada Owner"),
    EDITOR: ("bob", "Bob Editor"),
    VIEWER: ("cleo", "Cleo Viewer"),
    STRANGER: ("dan", "Dan Stranger"),
}


@pytest.fixture()
def env(monkeypatch):
    async def _noop_publish(rows):
        return None

    monkeypatch.setattr(comments_module, "publish_many", _noop_publish)
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            await conn.execute(text(
                "CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY,"
                " username VARCHAR, name VARCHAR)"
            ))
            pad_cols = ", ".join(f'"{c.name}"' for c in PadStore.__table__.columns)
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({pad_cols})"))
            for model in (
                PadMemberStore, PadCommentStore,
                NotificationStore, NotificationPreferenceStore,
            ):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(sync, checkfirst=True)
                )
            for user_id, (username, name) in USERS.items():
                await conn.execute(
                    text("INSERT INTO pad_ws.users (id, username, name)"
                         " VALUES (:id, :u, :n)"),
                    {"id": user_id.hex, "u": username, "n": name},
                )
            for pad_id, policy in (
                (PAD_ID, "whitelist"), (PUBLIC_PAD_ID, "public"),
                (PRIVATE_PAD_ID, "private"),
            ):
                await conn.execute(
                    text("INSERT INTO pad_ws.pads (id, owner_id, display_name,"
                         " sharing_policy) VALUES (:id, :o, 'Thermo', :p)"),
                    {"id": pad_id.hex, "o": OWNER.hex, "p": policy},
                )
            for pad_id in (PAD_ID, PUBLIC_PAD_ID, PRIVATE_PAD_ID):
                for user_id, role in (
                    (OWNER, "owner"), (EDITOR, "editor"), (VIEWER, "viewer"),
                ):
                    await conn.execute(
                        text("INSERT INTO pad_ws.pad_members"
                             " (id, pad_id, user_id, role)"
                             " VALUES (:id, :p, :u, :r)"),
                        {"id": uuid4().hex, "p": pad_id.hex,
                         "u": user_id.hex, "r": role},
                    )

    asyncio.run(setup())
    state = {"user": OWNER}

    async def override_session():
        async with factory() as session:
            yield session

    def fake_user():
        username, name = USERS[state["user"]]
        return SimpleNamespace(id=state["user"], username=username, name=name)

    app = FastAPI()
    app.include_router(comments_router, prefix="/api/pad")
    app.include_router(notifications_router, prefix="/api/notifications")
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[require_auth] = fake_user
    with TestClient(app) as client:
        yield client, state, factory


def as_user(state, user_id):
    state["user"] = user_id


def post(client, pad_id=PAD_ID, **payload):
    return client.post(f"/api/pad/{pad_id}/comments", json=payload)


def notifications(client, state, user_id):
    as_user(state, user_id)
    return client.get("/api/notifications").json()["notifications"]


def test_thread_reply_flattening_and_participants(env):
    client, state, _factory = env
    resp = post(client, body="First thread", anchor_id="block-1",
                anchor_label="Intro")
    assert resp.status_code == 201, resp.text
    root = resp.json()
    assert root["anchor_id"] == "block-1" and root["mine"] is True

    as_user(state, VIEWER)  # viewers may discuss, not edit the pad
    resp = post(client, body="Reply from viewer", parent_id=root["id"])
    assert resp.status_code == 201, resp.text
    reply = resp.json()
    assert reply["parent_id"] == root["id"]

    as_user(state, EDITOR)
    resp = post(client, body="Reply to reply", parent_id=reply["id"])
    assert resp.status_code == 201, resp.text
    assert resp.json()["parent_id"] == root["id"]  # flattened, one level

    body = client.get(f"/api/pad/{PAD_ID}/comments").json()
    assert body["can_comment"] is True and body["role"] == "editor"
    assert body["open_count"] == 1
    assert [p["username"] for p in body["participants"]] == ["ada", "bob", "cleo"]
    thread = body["threads"][0]
    assert thread["body"] == "First thread"
    assert [r["body"] for r in thread["replies"]] == [
        "Reply from viewer", "Reply to reply",
    ]
    assert thread["replies"][0]["author"]["name"] == "Cleo Viewer"

    # The root author got a comment notification per reply.
    notifs = notifications(client, state, OWNER)
    assert [n["type"] for n in notifs] == ["comment", "comment"]
    assert notifs[0]["payload"]["action"] == "reply"
    assert notifs[0]["payload"]["pad_name"] == "Thermo"


def test_mentions_by_id_and_username_notify_once(env):
    client, state, _factory = env
    resp = post(
        client,
        body="ping @cleo and @nobody, cc @bob",
        mention_user_ids=[str(EDITOR), str(VIEWER)],
    )
    assert resp.status_code == 201, resp.text
    assert set(resp.json()["mentioned_user_ids"]) == {str(EDITOR), str(VIEWER)}

    for user_id in (EDITOR, VIEWER):
        notifs = notifications(client, state, user_id)
        assert [n["type"] for n in notifs] == ["mention"]
        assert notifs[0]["payload"]["actor_name"] == "Ada Owner"
    assert notifications(client, state, STRANGER) == []

    # Mentioning someone without pad access is rejected, not stored.
    as_user(state, OWNER)
    resp = post(client, body="hi", mention_user_ids=[str(STRANGER)])
    assert resp.status_code == 422, resp.text

    # Self-mention never notifies.
    resp = post(client, body="note to @ada")
    assert resp.status_code == 201, resp.text
    assert notifications(client, state, OWNER) == []


def test_permissions_public_and_private(env):
    client, state, _factory = env
    post(client, body="shared thread")

    # Stranger on a whitelist pad: the pad does not exist for them.
    as_user(state, STRANGER)
    assert client.get(f"/api/pad/{PAD_ID}/comments").status_code == 404
    assert post(client, body="intrusion").status_code == 404

    # Public pad: stranger reads, cannot comment, is not mentionable.
    as_user(state, OWNER)
    post(client, pad_id=PUBLIC_PAD_ID, body="public thread")
    as_user(state, STRANGER)
    body = client.get(f"/api/pad/{PUBLIC_PAD_ID}/comments").json()
    assert body["can_comment"] is False and body["role"] is None
    assert len(body["threads"]) == 1
    assert post(client, pad_id=PUBLIC_PAD_ID, body="spam").status_code == 403
    as_user(state, OWNER)
    resp = post(client, pad_id=PUBLIC_PAD_ID, body="hi",
                mention_user_ids=[str(STRANGER)])
    assert resp.status_code == 422

    # Private pad members still comment normally.
    as_user(state, EDITOR)
    assert post(client, pad_id=PRIVATE_PAD_ID, body="ok").status_code == 201


def test_edit_delete_author_only_and_soft_delete(env):
    client, state, _factory = env
    root = post(client, body="original @bob").json()
    as_user(state, VIEWER)
    reply = post(client, body="keep me", parent_id=root["id"]).json()

    # Non-author cannot edit or delete.
    assert client.patch(
        f"/api/pad/{PAD_ID}/comments/{root['id']}", json={"body": "hacked"}
    ).status_code == 403
    assert client.delete(f"/api/pad/{PAD_ID}/comments/{root['id']}").status_code == 403

    # Edit notifies only newly mentioned users.
    as_user(state, OWNER)
    resp = client.patch(
        f"/api/pad/{PAD_ID}/comments/{root['id']}",
        json={"body": "edited @bob @cleo"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["edited_at"] is not None
    assert [n["type"] for n in notifications(client, state, EDITOR)] == ["mention"]
    assert [n["type"] for n in notifications(client, state, VIEWER)] == ["mention"]

    # Soft delete: body cleared, reply and thread shape survive.
    as_user(state, OWNER)
    resp = client.delete(f"/api/pad/{PAD_ID}/comments/{root['id']}")
    assert resp.status_code == 200 and resp.json()["deleted"] is True
    thread = client.get(f"/api/pad/{PAD_ID}/comments").json()["threads"][0]
    assert thread["deleted"] is True and thread["body"] == ""
    assert [r["id"] for r in thread["replies"]] == [reply["id"]]
    assert client.patch(
        f"/api/pad/{PAD_ID}/comments/{root['id']}", json={"body": "zombie"}
    ).status_code == 422


def test_resolve_reopen_flow(env):
    client, state, _factory = env
    as_user(state, VIEWER)
    root = post(client, body="question").json()
    reply = post(client, body="answer", parent_id=root["id"]).json()

    # Replies cannot be resolved; only roots carry resolution.
    assert client.post(
        f"/api/pad/{PAD_ID}/comments/{reply['id']}/resolve",
        json={"resolved": True},
    ).status_code == 422

    # A viewer who is not the author cannot resolve someone else's thread.
    as_user(state, OWNER)
    other = post(client, body="owner thread").json()
    as_user(state, VIEWER)
    assert client.post(
        f"/api/pad/{PAD_ID}/comments/{other['id']}/resolve",
        json={"resolved": True},
    ).status_code == 403

    # Editor resolves the viewer's thread; author is notified.
    as_user(state, EDITOR)
    resp = client.post(
        f"/api/pad/{PAD_ID}/comments/{root['id']}/resolve",
        json={"resolved": True},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["resolved_at"] is not None
    assert resp.json()["resolved_by"] == str(EDITOR)
    body = client.get(f"/api/pad/{PAD_ID}/comments").json()
    assert body["open_count"] == 1
    hidden = client.get(
        f"/api/pad/{PAD_ID}/comments?include_resolved=false"
    ).json()
    assert [t["id"] for t in hidden["threads"]] == [other["id"]]
    notifs = notifications(client, state, VIEWER)
    assert [n["payload"].get("action") for n in notifs] == ["resolved"]

    # Author reopens.
    resp = client.post(
        f"/api/pad/{PAD_ID}/comments/{root['id']}/resolve",
        json={"resolved": False},
    )
    assert resp.status_code == 200 and resp.json()["resolved_at"] is None


def test_validation_bounds(env):
    client, _state, _factory = env
    # Whitespace-only passes the schema length check, stripped server-side.
    assert post(client, body="   ").status_code == 422
    assert post(client, body="x" * 4001).status_code == 422
    assert post(client, body="ok", bogus=1).status_code == 422
    assert post(client, body="ok", parent_id=str(uuid4())).status_code == 404


def test_mcp_read_pad_comments_tool(env):
    """MCP read access (#73): registry, validation, permission-scoped read."""
    client, state, factory = env
    from routers import mcp_router as mcp

    assert "read_pad_comments" in mcp._READ_TOOLS
    assert mcp._TOOL_HANDLERS["read_pad_comments"] is mcp._tool_read_pad_comments
    assert mcp._valid_tool_arguments("read_pad_comments", {"pad_id": str(PAD_ID)})
    assert not mcp._valid_tool_arguments("read_pad_comments", {"pad_id": 3})
    assert not mcp._valid_tool_arguments(
        "read_pad_comments", {"pad_id": str(PAD_ID), "limit": 999}
    )

    root = post(client, body="agent, look here").json()
    as_user(state, VIEWER)
    post(client, body="reply", parent_id=root["id"])

    async def read(user_id):
        async with factory() as session:
            return await mcp._tool_read_pad_comments(
                {"pad_id": str(PAD_ID)}, user_id, session
            )

    result = asyncio.run(read(EDITOR))
    assert result["open_count"] == 1
    assert result["threads"][0]["author"] == "Ada Owner"
    assert result["threads"][0]["replies"][0]["body"] == "reply"
    with pytest.raises(ValueError):
        asyncio.run(read(STRANGER))
