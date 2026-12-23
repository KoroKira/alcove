"""pad.updated webhook coalescing without the per-hook COUNT (2026-12-23).

Autosave emits pad.updated every few hundred ms; create_deliveries ran
one COUNT round-trip per subscribed webhook (cap 20) to apply the 60 s
coalescing window -- synthetic dummy: 21 SELECTs / ~9.2 ms median for
20 hooks all coalesced, 21 / ~21 ms when all 20 deliveries are
created. The recent-delivery lookup is now one grouped SELECT
(2 SELECTs total, ~1.5-2.3 ms coalesced, ~4-4.5 ms created), with the
exact same set of deliveries created.

In-memory SQLite, real ORM models, schema ``pad_ws`` attached.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from database.models.webhook_model import WebhookDeliveryStore, WebhookStore
from services.webhooks import create_deliveries

OWNER, OTHER, PAD = uuid4(), uuid4(), uuid4()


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
                "CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY)"))
            for model in (WebhookStore, WebhookDeliveryStore):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(
                        sync, checkfirst=True))
            for user_id in (OWNER, OTHER):
                await conn.execute(
                    text("INSERT INTO pad_ws.users (id) VALUES (:id)"),
                    {"id": user_id.hex})

    asyncio.run(setup())
    yield engine, factory
    asyncio.run(engine.dispose())


def _snapshot(pad_id=PAD):
    return {"id": str(pad_id), "owner_id": str(OWNER),
            "display_name": "dummy", "pad_type": "document",
            "sharing_policy": "private", "created_at": None,
            "updated_at": None}


async def _hook(session, *, owner=OWNER, events=("pad.updated",),
                active=True):
    hook = WebhookStore(
        id=uuid4(), owner_id=owner, name="hook",
        url="https://hooks.example.com/x", secret="whsec_dummy",
        events=list(events), active=active, consecutive_failures=0)
    session.add(hook)
    await session.flush()
    return hook


async def _delivery(session, hook, *, when, event_name="pad.updated",
                    pad_id=PAD):
    session.add(WebhookDeliveryStore(
        id=uuid4(), webhook_id=hook.id, event=event_name, pad_id=pad_id,
        payload={}, status="success", attempts=1, created_at=when,
        next_attempt_at=when))
    await session.flush()


def _capture_selects(engine):
    statements = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    return statements, _capture


async def test_coalescing_exact_set_two_selects(env):
    engine, factory = env
    now = datetime.now(timezone.utc)
    expected, coalesced = [], []
    async with factory() as session:
        for i in range(20):
            hook = await _hook(session)
            if i % 4 == 0:
                # Recent pad.updated on this pad: coalesced.
                await _delivery(session, hook, when=now)
                coalesced.append(hook.id)
            elif i % 4 == 1:
                # Old delivery only: outside the window, not coalesced.
                await _delivery(session, hook,
                                when=now - timedelta(seconds=3600))
                expected.append(hook.id)
            elif i % 4 == 2:
                # Recent but another event / another pad: not coalesced.
                await _delivery(session, hook, when=now,
                                event_name="pad.created")
                await _delivery(session, hook, when=now, pad_id=uuid4())
                expected.append(hook.id)
            else:
                expected.append(hook.id)
        # Never eligible: unsubscribed, inactive, another owner's hook
        # (even with a recent delivery, it must not coalesce anyone).
        await _hook(session, events=("pad.created",))
        await _hook(session, active=False)
        foreign = await _hook(session, owner=OTHER)
        await _delivery(session, foreign, when=now)
        await session.commit()

    statements, capture = _capture_selects(engine)
    try:
        async with factory() as session:
            deliveries = await create_deliveries(
                session, OWNER, "pad.updated", _snapshot())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)

    # Anti-N+1 guard: hooks + one grouped recent lookup, however many.
    assert len(statements) == 2, statements
    assert sorted(d.webhook_id for d in deliveries) == sorted(expected)
    assert not ({d.webhook_id for d in deliveries} & set(coalesced))
    assert all(d.event == "pad.updated" and d.pad_id == PAD
               and d.status == "pending" and d.attempts == 0
               for d in deliveries)
    assert all(d.payload["event"] == "pad.updated"
               and d.payload["pad"] == _snapshot() for d in deliveries)
    assert len({d.payload["id"] for d in deliveries}) == len(deliveries)


async def test_no_coalescing_lookup_outside_pad_updated(env):
    engine, factory = env
    async with factory() as session:
        hook = await _hook(session, events=("pad.created",))
        await session.commit()

    statements, capture = _capture_selects(engine)
    try:
        async with factory() as session:
            deliveries = await create_deliveries(
                session, OWNER, "pad.created", _snapshot())
            # Nobody subscribed to pad.deleted: no lookup either.
            none = await create_deliveries(
                session, OWNER, "pad.deleted", _snapshot())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)

    assert [d.webhook_id for d in deliveries] == [hook.id]
    assert none == []
    assert len(statements) == 2, statements  # one hooks SELECT per call
