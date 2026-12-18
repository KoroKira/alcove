"""Notifications center (issue #74) against an in-memory SQLite database.

Real ORM models for notifications/preferences; users/pads are loose raw
tables (Postgres-only columns) carrying the names the FKs reference.
Schema ``pad_ws`` is an attached in-memory database, as in
test_review_router.py.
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

from application.notifications import notify
from database.database import get_session
from database.models.notification_model import (
    NotificationPreferenceStore,
    NotificationStore,
)
from dependencies import require_auth
from routers.notifications_router import notifications_router

OWNER = uuid4()
OTHER = uuid4()
PAD_ID = uuid4()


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
            await conn.execute(text(
                "CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY)"
            ))
            await conn.execute(text(
                "CREATE TABLE pad_ws.pads (id CHAR(32) PRIMARY KEY)"
            ))
            for model in (NotificationStore, NotificationPreferenceStore):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(sync, checkfirst=True)
                )

    asyncio.run(setup())
    state = {"user": OWNER}

    async def override_session():
        async with factory() as session:
            yield session

    app = FastAPI()
    app.include_router(notifications_router, prefix="/api/notifications")
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(id=state["user"])
    with TestClient(app) as client:
        yield client, factory, state


def _emit(factory, **kwargs):
    async def run():
        async with factory() as session:
            row = await notify(session, **kwargs)
            await session.commit()
            return row

    return asyncio.run(run())


def test_share_notification_list_and_read_state(env):
    client, factory, _ = env
    _emit(factory, user_id=OWNER, type_="pad_shared", actor_user_id=OTHER,
          pad_id=PAD_ID, payload={"pad_name": "Thermo", "role": "editor",
                                   "actor_name": "Ada"})
    resp = client.get("/api/notifications")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["unread_count"] == 1
    notif = body["notifications"][0]
    assert notif["type"] == "pad_shared"
    assert notif["actor_type"] == "user"
    assert notif["payload"]["pad_name"] == "Thermo"
    assert notif["read_at"] is None

    resp = client.post(f"/api/notifications/{notif['id']}/read")
    assert resp.status_code == 200 and resp.json()["read_at"]
    assert client.get("/api/notifications/unread-count").json() == {"unread_count": 0}
    assert client.get("/api/notifications?unread_only=true").json()["notifications"] == []


def test_notifications_are_scoped_to_recipient(env):
    client, factory, state = env
    _emit(factory, user_id=OTHER, type_="pad_shared", payload={"pad_name": "Secret"})
    assert client.get("/api/notifications").json()["notifications"] == []
    other_id = client.get("/api/notifications").json()
    assert other_id["unread_count"] == 0
    # Marking someone else's notification is a 404, not a leak.
    state["user"] = OTHER
    notif = client.get("/api/notifications").json()["notifications"][0]
    state["user"] = OWNER
    assert client.post(f"/api/notifications/{notif['id']}/read").status_code == 404


def test_read_all(env):
    client, factory, _ = env
    for name in ("A", "B"):
        _emit(factory, user_id=OWNER, type_="pad_shared", payload={"pad_name": name})
    assert client.post("/api/notifications/read-all").json() == {"marked_read": 2}
    assert client.get("/api/notifications/unread-count").json() == {"unread_count": 0}


def test_agent_writes_collapse_while_unread(env):
    client, factory, _ = env
    for _ in range(3):
        _emit(factory, user_id=OWNER, type_="agent_write", actor_user_id=OWNER,
              actor_type="agent", pad_id=PAD_ID,
              payload={"pad_name": "Agent pad", "action": "updated"})
    body = client.get("/api/notifications").json()
    assert body["unread_count"] == 1
    notif = body["notifications"][0]
    assert notif["actor_type"] == "agent"
    assert notif["payload"]["count"] == 3
    # After reading, the next agent write starts a fresh notification.
    client.post(f"/api/notifications/{notif['id']}/read")
    _emit(factory, user_id=OWNER, type_="agent_write", actor_type="agent",
          pad_id=PAD_ID, payload={"pad_name": "Agent pad", "action": "updated"})
    assert client.get("/api/notifications/unread-count").json() == {"unread_count": 1}


def test_preferences_default_on_and_gate_emission(env):
    client, factory, _ = env
    prefs = client.get("/api/notifications/preferences").json()["preferences"]
    assert prefs["pad_shared"] is True and prefs["agent_write"] is True
    assert set(prefs) == {
        "pad_shared", "pad_share_removed", "agent_write",
        "invitation_request", "invitation_accepted", "key_budget",
        "agent_approval", "mention", "comment",
    }
    resp = client.put("/api/notifications/preferences",
                      json={"preferences": {"agent_write": False}})
    assert resp.status_code == 200, resp.text
    assert resp.json()["preferences"]["agent_write"] is False

    row = _emit(factory, user_id=OWNER, type_="agent_write", actor_type="agent",
                pad_id=PAD_ID, payload={"pad_name": "Quiet"})
    assert row is None
    assert client.get("/api/notifications").json()["notifications"] == []

    assert client.put("/api/notifications/preferences",
                      json={"preferences": {"nope": True}}).status_code == 422
