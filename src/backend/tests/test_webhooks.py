"""Outbound webhooks (#60): CRUD, HMAC signing, bounded retries, SSRF.

Runs against in-memory SQLite with schema ``pad_ws`` attached (same
pattern as test_review_router); the HTTP poster is injected, so no
network is touched. The pinned-POST tests reuse fake DNS/opener seams
from services.public_http.
"""
import asyncio
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import routers.webhooks_router as webhooks_router_module
import services.webhooks as webhooks
from database.models.webhook_model import WebhookDeliveryStore, WebhookStore
from routers.webhooks_router import (
    WebhookCreate,
    WebhookUpdate,
    create_webhook,
    delete_webhook,
    list_deliveries,
    list_webhooks,
    rotate_secret,
    test_webhook as send_test_webhook,
    update_webhook,
)
from services.public_http import post_public_url
from services.webhooks import (
    attempt_delivery,
    build_payload,
    create_deliveries,
    deliver_due,
    pad_snapshot,
    schedule_pad_event,
    sign,
)

OWNER = uuid4()
OTHER = uuid4()


@pytest.fixture()
async def session():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
        await conn.execute(
            text("CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY)")
        )
        for table in (WebhookStore.__table__, WebhookDeliveryStore.__table__):
            await conn.run_sync(
                lambda sync, t=table: t.create(sync, checkfirst=True)
            )
        for user_id in (OWNER, OTHER):
            await conn.execute(
                text("INSERT INTO pad_ws.users (id) VALUES (:id)"),
                {"id": user_id.hex},
            )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        yield db
    await engine.dispose()


@pytest.fixture(autouse=True)
def _public_url_ok(monkeypatch):
    async def fake_validate(url, **kwargs):
        if "127.0.0.1" in url or "10." in url:
            raise HTTPException(400, "private")
        return ["93.184.216.34"]

    monkeypatch.setattr(
        webhooks_router_module, "validate_public_url", fake_validate
    )


def owner():
    return SimpleNamespace(id=OWNER)


def snapshot(pad_id=None):
    return {
        "id": str(pad_id or uuid4()),
        "owner_id": str(OWNER),
        "display_name": "Cours thermo",
        "pad_type": "document",
        "sharing_policy": "private",
        "created_at": None,
        "updated_at": None,
    }


async def make_hook(session, events=("pad.created",), active=True, **kwargs):
    hook = WebhookStore(
        id=uuid4(),
        owner_id=OWNER,
        name=kwargs.pop("name", "n8n"),
        url="https://hooks.example.com/alcove",
        secret="whsec_testsecret",
        events=list(events),
        active=active,
        consecutive_failures=kwargs.pop("consecutive_failures", 0),
        **kwargs,
    )
    session.add(hook)
    await session.commit()
    return hook


# ── Signing / payload ────────────────────────────────────────────────────

def test_signature_verifies_and_detects_tampering():
    body = b'{"event":"pad.created"}'
    signature = sign("whsec_abc", 1_700_000_000, body)
    expected = "sha256=" + hmac.new(
        b"whsec_abc", b"1700000000." + body, hashlib.sha256
    ).hexdigest()
    assert signature == expected
    assert sign("whsec_abc", 1_700_000_000, body + b" ") != signature
    assert sign("whsec_other", 1_700_000_000, body) != signature


def test_payload_is_metadata_only():
    pad = SimpleNamespace(
        id=uuid4(), owner_id=OWNER, display_name="Secret notes",
        pad_type="document", sharing_policy="private",
        created_at=None, updated_at=None, data={"content": "do not leak"},
    )
    payload = build_payload("pad.created", pad_snapshot(pad))
    assert payload["event"] == "pad.created"
    assert payload["pad"]["display_name"] == "Secret notes"
    assert "content" not in json.dumps(payload)
    assert "do not leak" not in json.dumps(payload)


def test_create_validation_rejects_unknown_events_and_extra_fields():
    with pytest.raises(ValidationError):
        WebhookCreate(name="x", url="https://e.example", events=["pad.exploded"])
    with pytest.raises(ValidationError):
        WebhookCreate(name="x", url="https://e.example", events=[])
    with pytest.raises(ValidationError):
        WebhookCreate(
            name="x", url="https://e.example",
            events=["pad.created"], owner_id=str(OTHER),
        )
    body = WebhookCreate(
        name=" x ", url=" https://e.example ",
        events=["pad.created", "pad.created"],
    )
    assert (body.name, body.url, body.events) == (
        "x", "https://e.example", ["pad.created"],
    )


# ── CRUD ─────────────────────────────────────────────────────────────────

async def test_crud_lifecycle_secret_shown_once_and_owner_scoped(session):
    created = await create_webhook(
        WebhookCreate(
            name="Hermes", url="https://hooks.example.com/a",
            events=["pad.created", "pad.deleted"],
        ),
        owner(), session,
    )
    assert created.status_code == 201
    assert created.headers["cache-control"] == "no-store"
    body = json.loads(created.body)
    secret, hook_id = body["secret"], UUID(body["webhook"]["id"])
    assert secret.startswith("whsec_")
    assert "secret" not in body["webhook"]

    listed = json.loads((await list_webhooks(owner(), session)).body)
    assert [h["id"] for h in listed["webhooks"]] == [str(hook_id)]
    assert secret.encode() not in json.dumps(listed).encode()
    assert json.loads(
        (await list_webhooks(SimpleNamespace(id=OTHER), session)).body
    )["webhooks"] == []

    with pytest.raises(HTTPException) as denied:
        await update_webhook(
            uuid4(), WebhookUpdate(active=False),
            SimpleNamespace(id=OTHER), session,
        )
    assert denied.value.status_code == 404

    updated = json.loads((await update_webhook(
        hook_id, WebhookUpdate(active=False, events=["pad.shared"]),
        owner(), session,
    )).body)["webhook"]
    assert updated["active"] is False and updated["events"] == ["pad.shared"]

    rotated = json.loads(
        (await rotate_secret(hook_id, owner(), session)).body
    )
    assert rotated["secret"].startswith("whsec_")
    assert rotated["secret"] != secret

    await delete_webhook(hook_id, owner(), session)
    assert json.loads((await list_webhooks(owner(), session)).body)["webhooks"] == []


async def test_create_rejects_private_target(session):
    with pytest.raises(HTTPException) as denied:
        await create_webhook(
            WebhookCreate(
                name="lan", url="http://127.0.0.1:5678/webhook",
                events=["pad.created"],
            ),
            owner(), session,
        )
    assert denied.value.status_code == 400


async def test_test_endpoint_delivers_signed_ping(session, monkeypatch):
    hook = await make_hook(session)
    seen = {}

    async def fake_poster(url, body, headers):
        seen.update(url=url, body=body, headers=headers)
        return 204

    monkeypatch.setattr(webhooks, "_default_poster", fake_poster)
    result = json.loads((await send_test_webhook(hook.id, owner(), session)).body)
    assert result["delivery"]["status"] == "success"
    assert result["delivery"]["event"] == "webhook.test"
    assert seen["headers"]["X-Alcove-Event"] == "webhook.test"
    timestamp = int(seen["headers"]["X-Alcove-Timestamp"])
    assert seen["headers"]["X-Alcove-Signature"] == sign(
        hook.secret, timestamp, seen["body"]
    )
    deliveries = json.loads(
        (await list_deliveries(hook.id, owner(), session)).body
    )["deliveries"]
    assert len(deliveries) == 1 and deliveries[0]["attempts"] == 1


# ── Fan-out / coalescing ─────────────────────────────────────────────────

async def test_fanout_respects_subscription_and_active(session):
    await make_hook(session, events=("pad.created",))
    await make_hook(session, events=("pad.deleted",), name="other-event")
    await make_hook(session, events=("pad.created",), active=False, name="off")
    deliveries = await create_deliveries(
        session, OWNER, "pad.created", snapshot()
    )
    assert len(deliveries) == 1
    assert deliveries[0].payload["pad"]["display_name"] == "Cours thermo"


async def test_updated_events_are_coalesced_per_pad(session):
    await make_hook(session, events=("pad.updated",))
    pad_id = uuid4()
    first = await create_deliveries(
        session, OWNER, "pad.updated", snapshot(pad_id)
    )
    second = await create_deliveries(
        session, OWNER, "pad.updated", snapshot(pad_id)
    )
    other_pad = await create_deliveries(
        session, OWNER, "pad.updated", snapshot()
    )
    assert len(first) == 1 and second == [] and len(other_pad) == 1


# ── Attempts / retries ───────────────────────────────────────────────────

async def _delivery(session, hook, attempts=0):
    delivery = WebhookDeliveryStore(
        id=uuid4(), webhook_id=hook.id, event="pad.created",
        pad_id=uuid4(), payload=build_payload("pad.created", snapshot()),
        status="pending", attempts=attempts,
        next_attempt_at=datetime.now(timezone.utc),
    )
    session.add(delivery)
    await session.commit()
    return delivery


async def test_attempt_success_records_status(session):
    hook = await make_hook(session, consecutive_failures=3)
    delivery = await _delivery(session, hook)

    async def poster(url, body, headers):
        return 200

    await attempt_delivery(session, delivery, poster)
    assert delivery.status == "success" and delivery.attempts == 1
    assert delivery.response_status == 200 and delivery.delivered_at
    assert hook.consecutive_failures == 0 and hook.last_status == 200


async def test_retryable_failure_backs_off_then_exhausts(session):
    hook = await make_hook(session)
    delivery = await _delivery(session, hook)

    async def poster(url, body, headers):
        return 503

    before = datetime.now(timezone.utc)
    await attempt_delivery(session, delivery, poster)
    assert delivery.status == "pending" and delivery.error == "HTTP 503"
    assert delivery.next_attempt_at >= before + timedelta(seconds=25)

    delivery.attempts = webhooks.MAX_ATTEMPTS - 1
    await attempt_delivery(session, delivery, poster)
    assert delivery.status == "failed" and delivery.next_attempt_at is None
    assert hook.consecutive_failures == 1


async def test_client_error_and_redirect_are_terminal(session):
    hook = await make_hook(session)
    for status in (400, 302):
        delivery = await _delivery(session, hook)

        async def poster(url, body, headers, status=status):
            return status

        await attempt_delivery(session, delivery, poster)
        assert delivery.status == "failed" and delivery.attempts == 1


async def test_network_error_is_retryable(session):
    hook = await make_hook(session)
    delivery = await _delivery(session, hook)

    async def poster(url, body, headers):
        raise HTTPException(502, "Délai dépassé")

    await attempt_delivery(session, delivery, poster)
    assert delivery.status == "pending"
    assert "Délai dépassé" in delivery.error


async def test_auto_disable_after_consecutive_failures(session, monkeypatch):
    monkeypatch.setattr(webhooks, "AUTO_DISABLE_FAILURES", 2)
    hook = await make_hook(session, consecutive_failures=1)
    delivery = await _delivery(session, hook)

    async def poster(url, body, headers):
        return 404

    await attempt_delivery(session, delivery, poster)
    assert hook.active is False


async def test_deliver_due_only_attempts_due(session):
    hook = await make_hook(session)
    due = await _delivery(session, hook)
    future = await _delivery(session, hook)
    future.next_attempt_at = datetime.now(timezone.utc) + timedelta(hours=1)
    await session.commit()

    async def poster(url, body, headers):
        return 200

    assert await deliver_due(session, poster) == 1
    assert due.status == "success" and future.status == "pending"


def test_schedule_noops_when_disabled_or_unknown_event(monkeypatch):
    monkeypatch.setenv("ALCOVE_WEBHOOKS_ENABLED", "false")
    pad = SimpleNamespace(
        id=uuid4(), owner_id=OWNER, display_name="x", pad_type="canvas",
        sharing_policy="private", created_at=None, updated_at=None,
    )
    schedule_pad_event(OWNER, "pad.created", pad)  # must not raise/schedule
    monkeypatch.setenv("ALCOVE_WEBHOOKS_ENABLED", "true")
    schedule_pad_event(OWNER, "pad.exploded", pad)


# ── Pinned POST (SSRF) ───────────────────────────────────────────────────

class _FakeReader:
    def __init__(self, data: bytes):
        self.data = data

    async def read(self, n: int) -> bytes:
        chunk, self.data = self.data[:n], self.data[n:]
        return chunk


class _FakeWriter:
    def __init__(self):
        self.written = bytearray()

    def write(self, data: bytes):
        self.written += data

    async def drain(self):
        pass

    def close(self):
        pass


def test_post_public_url_pins_ip_and_sends_body():
    writer = _FakeWriter()
    opened = {}

    async def resolver(host, port):
        return ["93.184.216.34"]

    async def opener(ip, port, use_tls, server_hostname, timeout):
        opened.update(ip=ip, port=port, host=server_hostname)
        return _FakeReader(b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n"), writer

    response = asyncio.run(post_public_url(
        "https://hooks.example.com/alcove?x=1", b'{"a":1}',
        headers={"Content-Type": "application/json", "X-Alcove-Event": "pad.created"},
        _resolver=resolver, _opener=opener,
    ))
    assert response.status_code == 204
    assert opened == {"ip": "93.184.216.34", "port": 443, "host": "hooks.example.com"}
    request = bytes(writer.written)
    assert request.startswith(b"POST /alcove?x=1 HTTP/1.1\r\n")
    assert b"Content-Length: 7\r\n" in request
    assert request.endswith(b'{"a":1}')


def test_post_public_url_blocks_private_and_never_follows_redirect():
    async def private_resolver(host, port):
        return ["192.168.1.20"]

    with pytest.raises(HTTPException):
        asyncio.run(post_public_url(
            "https://hooks.example.com/", b"{}", _resolver=private_resolver,
        ))
    with pytest.raises(HTTPException):
        asyncio.run(post_public_url("http://127.0.0.1:5678/hook", b"{}"))

    writer = _FakeWriter()

    async def resolver(host, port):
        return ["93.184.216.34"]

    async def opener(ip, port, use_tls, server_hostname, timeout):
        return _FakeReader(
            b"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1/admin\r\n"
            b"Content-Length: 0\r\n\r\n"
        ), writer

    response = asyncio.run(post_public_url(
        "https://hooks.example.com/", b"{}",
        _resolver=resolver, _opener=opener,
    ))
    assert response.status_code == 302  # returned, not followed
