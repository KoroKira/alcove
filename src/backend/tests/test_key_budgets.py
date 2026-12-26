"""Tests for per-key daily budgets (#262): services.key_budgets charging,
the MCP endpoint 429 refusal, and ceiling validation at mint time.

The charge core runs against a real (sqlite) table with the same column
names as mcp_api_keys/api_tokens, so the conditional UPDATE, the
all-or-nothing refusal and the UTC day rollover are exercised for real,
not mocked. PostgreSQL row-lock serialisation is the same statement.
"""
import asyncio
import json
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy import Column, Date, Integer, String
from sqlalchemy.orm import declarative_base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import routers.mcp_router as mcp_router
from services.key_budgets import (
    BudgetExceeded,
    charge,
    usage_snapshot,
    validate_limits,
)
from services.mcp_api_key_service import create_api_key, rotate_api_key

Base = declarative_base()


class FakeKey(Base):
    __tablename__ = "fake_keys"
    id = Column(String(36), primary_key=True)
    daily_call_limit = Column(Integer, nullable=True)
    daily_write_limit = Column(Integer, nullable=True)
    daily_pad_limit = Column(Integer, nullable=True)
    usage_day = Column(Date, nullable=True)
    calls_today = Column(Integer, nullable=False, default=0)
    writes_today = Column(Integer, nullable=False, default=0)
    pads_today = Column(Integer, nullable=False, default=0)


async def _session_with_key(**fields):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    session = factory()
    key = FakeKey(id=str(uuid4()), **fields)
    session.add(key)
    await session.commit()
    return engine, session, key


NOW = datetime(2026, 12, 18, 10, 30, tzinfo=timezone.utc)


# ── validation / snapshot ─────────────────────────────────────────────

def test_validate_limits_defaults_unlimited():
    assert validate_limits() == {
        "daily_call_limit": None,
        "daily_write_limit": None,
        "daily_pad_limit": None,
    }
    assert validate_limits(10, None, 3)["daily_pad_limit"] == 3


@pytest.mark.parametrize("bad", [0, -1, True, "10", 1_000_001, 1.5])
def test_validate_limits_rejects_bad_ceilings(bad):
    with pytest.raises(ValueError):
        validate_limits(daily_call_limit=bad)


def test_usage_snapshot_zeroes_stale_day():
    row = SimpleNamespace(
        daily_call_limit=100, daily_write_limit=None, daily_pad_limit=5,
        usage_day=date(2026, 12, 17), calls_today=42, writes_today=7, pads_today=2,
    )
    snap = usage_snapshot(row, now=NOW)
    assert snap["calls_today"] == 0 and snap["pads_today"] == 0
    assert snap["daily_call_limit"] == 100 and snap["daily_write_limit"] is None
    assert snap["resets_at"].startswith("2026-12-19T00:00:00")


# ── charge core ───────────────────────────────────────────────────────

def test_charge_unlimited_key_counts_without_refusing():
    async def scenario():
        engine, session, key = await _session_with_key()
        for _ in range(5):
            result = await charge(session, FakeKey, key.id, calls=1, writes=1, now=NOW)
        await session.commit()
        assert result.usage["calls_today"] == 5
        assert result.usage["writes_today"] == 5
        assert result.alerts == ()
        await session.close()
        await engine.dispose()
    asyncio.run(scenario())


def test_charge_refuses_at_ceiling_and_counts_nothing():
    async def scenario():
        engine, session, key = await _session_with_key(daily_write_limit=1)
        await charge(session, FakeKey, key.id, calls=1, writes=1, now=NOW)
        await session.commit()
        with pytest.raises(BudgetExceeded) as exc:
            await charge(session, FakeKey, key.id, calls=1, writes=1, pads=1, now=NOW)
        assert exc.value.budget == "writes"
        assert exc.value.limit == 1 and exc.value.used == 1
        assert exc.value.retry_after > 0
        await session.rollback()
        await session.refresh(key)
        # All-or-nothing: the refused call did not eat call/pad budget.
        assert key.calls_today == 1 and key.pads_today == 0
        # A read still fits: only the write ceiling is exhausted.
        result = await charge(session, FakeKey, key.id, calls=1, now=NOW)
        assert result.usage["calls_today"] == 2
        await session.close()
        await engine.dispose()
    asyncio.run(scenario())


def test_charge_day_rollover_resets_counters():
    async def scenario():
        engine, session, key = await _session_with_key(
            daily_call_limit=2, usage_day=date(2026, 12, 17),
            calls_today=2, writes_today=9, pads_today=9,
        )
        result = await charge(session, FakeKey, key.id, calls=1, now=NOW)
        assert result.usage["calls_today"] == 1
        assert result.usage["writes_today"] == 0
        await session.close()
        await engine.dispose()
    asyncio.run(scenario())


def test_charge_alerts_cross_80_then_100_once():
    async def scenario():
        engine, session, key = await _session_with_key(daily_call_limit=10)
        seen = []
        for _ in range(10):
            result = await charge(session, FakeKey, key.id, calls=1, now=NOW)
            seen.extend((a.budget, a.threshold, a.used) for a in result.alerts)
        assert seen == [("calls", 80, 8), ("calls", 100, 10)]
        await session.close()
        await engine.dispose()
    asyncio.run(scenario())


def test_charge_unknown_key_raises_keyerror():
    async def scenario():
        engine, session, key = await _session_with_key()
        with pytest.raises(KeyError):
            await charge(session, FakeKey, str(uuid4()), calls=1, now=NOW)
        await session.close()
        await engine.dispose()
    asyncio.run(scenario())


# ── mint / rotate ─────────────────────────────────────────────────────

def _mock_session():
    session = MagicMock()
    session.add = MagicMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    return session


def test_create_api_key_stores_ceilings_and_rejects_invalid():
    _token, row = asyncio.run(create_api_key(
        _mock_session(), uuid4(), name="agent", scopes=("read", "write"),
        daily_call_limit=500, daily_pad_limit=20,
    ))
    assert row.daily_call_limit == 500
    assert row.daily_write_limit is None
    assert row.daily_pad_limit == 20
    with pytest.raises(ValueError):
        asyncio.run(create_api_key(_mock_session(), uuid4(), daily_call_limit=0))


def test_rotate_preserves_ceilings():
    session = _mock_session()
    _token, row = asyncio.run(create_api_key(
        session, uuid4(), name="agent", daily_call_limit=50))
    result = MagicMock()
    result.scalar_one_or_none.return_value = row
    # #260: rotation also cancels pending proposals (none here).
    result.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=result)
    _new_token, new_row = asyncio.run(rotate_api_key(session, row.public_id))
    assert new_row.daily_call_limit == 50


# ── MCP endpoint refusal ──────────────────────────────────────────────

class _FakeRequest:
    def __init__(self, body, headers=None):
        self._body = body
        self.headers = headers or {}

    async def json(self):
        return self._body


def test_mcp_tools_call_budget_refusal_is_explicit_429(monkeypatch):
    owner, key_id = uuid4(), uuid4()
    principal = mcp_router.McpPrincipal(
        owner, frozenset({"read", "write"}), key_id=key_id, key_name="agent")
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    monkeypatch.setattr(
        mcp_router, "verify_api_key_principal", AsyncMock(return_value=principal))

    session = MagicMock()
    session.commit = AsyncMock()
    session.add = MagicMock()
    # #261: the refusal audit is hash-chained, which reads the previous
    # link (and takes the advisory lock) through session.execute.
    session.execute = AsyncMock(
        return_value=MagicMock(scalar_one_or_none=lambda: None))

    @asynccontextmanager
    async def fake_async_session():
        yield session

    monkeypatch.setattr(mcp_router, "async_session", fake_async_session)
    exceeded = BudgetExceeded(
        "calls", 100, 100, NOW + timedelta(days=1))
    monkeypatch.setattr(
        mcp_router, "charge", AsyncMock(side_effect=exceeded))
    handler = AsyncMock()
    monkeypatch.setitem(mcp_router._TOOL_HANDLERS, "list_recent", handler)

    body = {
        "jsonrpc": "2.0", "id": 7, "method": "tools/call",
        "params": {"name": "list_recent", "arguments": {}},
    }
    request = _FakeRequest(body, headers={"authorization": "Bearer amk_x_y"})
    response = asyncio.run(mcp_router.mcp_endpoint(request))

    assert response.status_code == 429
    assert int(response.headers["retry-after"]) > 0
    payload = json.loads(response.body)
    assert payload["error"]["data"]["code"] == "budget_exceeded"
    assert payload["error"]["data"]["budget"] == "calls"
    assert "Settings" in payload["error"]["message"]
    handler.assert_not_called()
    # Refusal is journalised in the audit trail, then committed.
    audit_rows = [call.args[0] for call in session.add.call_args_list]
    assert any(
        getattr(row, "action", None) == "mcp_key.budget_exceeded"
        for row in audit_rows
    )
    session.commit.assert_awaited()


# ── integration: full lifecycle on real PostgreSQL ───────────────────

@pytest.mark.integration
async def test_budget_lifecycle_mcp_and_api_token(integration_session):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from application.api_tokens import ApiTokenService
    from application.principal import Principal
    from database.models import UserStore
    from routers.mcp_keys_router import (
        McpKeyBudgets, McpKeyCreate, create_key, list_keys, revoke_key,
        update_key_budgets,
    )

    owner_id, other_id = uuid4(), uuid4()
    integration_session.add_all([
        UserStore(id=identity, username=f"budgets-{identity}",
                  email=f"{identity}@example.test")
        for identity in (owner_id, other_id)
    ])
    await integration_session.commit()
    owner = SimpleNamespace(id=owner_id)
    other = SimpleNamespace(id=other_id)

    # MCP key minted with ceilings; list exposes ceilings + counters.
    created = json.loads((await create_key(
        McpKeyCreate(name="budgeted", allow_write=True,
                     daily_call_limit=10, daily_pad_limit=2),
        owner, integration_session)).body)
    assert created["key"]["daily_call_limit"] == 10
    assert created["key"]["daily_write_limit"] is None
    assert created["key"]["calls_today"] == 0
    public_id = created["key"]["public_id"]

    # Edit: raise calls, clear pads back to unlimited; foreign owner 404.
    updated = json.loads((await update_key_budgets(
        public_id,
        McpKeyBudgets(daily_call_limit=25, daily_pad_limit=None),
        owner, integration_session)).body)
    assert updated["key"]["daily_call_limit"] == 25
    assert updated["key"]["daily_pad_limit"] is None
    with pytest.raises(HTTPException) as denied:
        await update_key_budgets(
            public_id, McpKeyBudgets(daily_call_limit=1),
            other, integration_session)
    assert denied.value.status_code == 404

    # Revoked keys refuse budget edits.
    await revoke_key(public_id, owner, integration_session)
    with pytest.raises(HTTPException) as conflict:
        await update_key_budgets(
            public_id, McpKeyBudgets(daily_call_limit=1),
            owner, integration_session)
    assert conflict.value.status_code == 409
    listed = json.loads((await list_keys(owner, integration_session)).body)
    assert listed["keys"][0]["daily_call_limit"] == 25

    # API token: one call per day, second refused, edit lifts the cap.
    principal = Principal(id=owner_id)
    service = ApiTokenService(integration_session)
    token_row, raw = await service.create(
        principal, name="budgeted-api", scopes=["pads:read"],
        expires_in_days=30, daily_call_limit=1)
    assert await service.authenticate(raw) is not None
    with pytest.raises(BudgetExceeded):
        await service.authenticate(raw)
    await service.update_budgets(
        principal, token_row.id, {"daily_call_limit": None})
    assert await service.authenticate(raw) is not None
