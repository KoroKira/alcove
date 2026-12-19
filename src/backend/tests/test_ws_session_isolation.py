"""Lot D: WebSocket DB sessions are short-lived.

No session is held for the socket's life: bearer auth, the initial
access check, each mutation authorization and each periodic access
re-check open their own session and close it right after, so an idle
socket pins no pooled DB connection. This test tracks every session
the endpoint creates and asserts they are distinct and all closed
after disconnect; the last client leaving also stops the canvas
worker for the pad.
"""
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from application.api_tokens import ApiTokenService
from application.principal import Principal
from cache import RedisClient
from database.models import PadMemberStore, PadStore, UserStore
from routers import ws_router


@pytest.mark.integration
async def test_ws_sessions_are_short_and_all_closed(
    integration_session, integration_database_url, monkeypatch,
):
    owner_id = uuid4()
    integration_session.add(UserStore(id=owner_id, username=f"ws-iso-{owner_id}", email=f"{owner_id}@example.test"))
    pad = PadStore(id=uuid4(), owner_id=owner_id, display_name="iso", data={"elements": []},
                   sharing_policy="private", whitelist=[], pad_type="canvas")
    integration_session.add(pad)
    await integration_session.flush()
    integration_session.add(PadMemberStore(pad_id=pad.id, user_id=owner_id, role="owner"))
    await integration_session.commit()
    _token, raw = await ApiTokenService(integration_session).create(
        Principal(id=owner_id), name="iso", scopes=["pads:read", "pads:write"], expires_in_days=30)

    engine = create_async_engine(integration_database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    created, closed = [], []

    def tracked_session():
        session = factory()
        original_close = session.close

        async def close():
            closed.append(session)
            await original_close()
        session.close = close
        created.append(session)
        return session

    worker_calls = []

    class FakeWorker:
        worker_id = "iso-worker"
        async def flush_pad(self, _pad_id): worker_calls.append("flush")
        async def start_processing_pad(self, _pad_id): worker_calls.append("start")
        async def stop_processing_pad(self, _pad_id, graceful=True): worker_calls.append("stop")
        async def save_pad(self, _pad_id): worker_calls.append("save")

    async def connected_users():
        return []
    fake_pad = SimpleNamespace(id=pad.id, owner_id=owner_id, display_name="iso", data=pad.data, pad_type="canvas",
                               sharing_policy="private", whitelist=[], get_connected_users=connected_users)

    app = FastAPI()
    app.include_router(ws_router.ws_router)
    monkeypatch.setattr(ws_router, "async_session", tracked_session)
    monkeypatch.setattr(ws_router.Pad, "get_by_id", AsyncMock(return_value=fake_pad))
    monkeypatch.setattr(ws_router.CanvasWorker, "get_instance", AsyncMock(return_value=FakeWorker()))
    monkeypatch.setattr(ws_router, "PAD_DEV_MODE", True)
    await RedisClient.close()

    try:
        with TestClient(app) as client:
            with client.websocket_connect(f"/ws/pad/{pad.id}", headers={"Authorization": f"Bearer {raw}"}) as websocket:
                assert websocket.receive_json()["type"] == "connected"
                # Pointer: no DB. Mutation: one short session.
                websocket.send_json({"type": "pointer_update", "data": {"x": 1, "y": 2}})
                websocket.send_json({"type": "scene_update", "data": {"elements": []}})
                time.sleep(0.5)
            time.sleep(0.5)
    finally:
        await RedisClient.close()
        await engine.dispose()

    # Bearer auth + initial access + periodic check + mutation each
    # opened a session; every one is distinct and closed, including
    # after disconnect (nothing held for the socket's life).
    assert len(created) >= 3, created
    assert len({id(s) for s in created}) == len(created)
    assert all(any(s is c for c in closed) for s in created), (
        "every WS session must be closed"
    )
    # First (only) client started the canvas worker; last leaving
    # stopped it gracefully instead of leaving it running forever.
    assert "start" in worker_calls and "stop" in worker_calls, worker_calls
    assert pad.id not in ws_router._pad_clients
    assert str(owner_id) not in ws_router._ws_per_user
