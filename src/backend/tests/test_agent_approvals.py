"""Human approvals for agent writes (#260).

Real ORM tables on in-memory SQLite (schema pad_ws attached, as in
test_notifications.py): proposal creation/dedupe, approve-replays-once,
reject/expiry/cancel never apply, replay failure trace, audit +
notification emission, the MCP endpoint gate (write blocked without
approval, check_proposal polling) and the API-token gate.
"""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import routers.agent_approvals_router as approvals_router
import routers.mcp_router as mcp_router
from application.agent_approvals import (
    ProposalError,
    approve_proposal,
    build_preview,
    cancel_for_credential,
    create_proposal,
    list_proposals,
    reject_proposal,
)
from application.api_tokens import ApiTokenError, ApiTokenService
from application.principal import Principal
from database.database import get_session
from database.models.agent_proposal_model import AgentWriteProposalStore
from database.models.audit_event_model import AuditEventStore
from database.models.notification_model import (
    NotificationPreferenceStore,
    NotificationStore,
)
from dependencies import require_auth

OWNER = uuid4()
KEY_ID = uuid4()


@pytest.fixture()
def factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            await conn.execute(text(
                "CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY)"))
            await conn.execute(text(
                "CREATE TABLE pad_ws.pads (id CHAR(32) PRIMARY KEY, "
                "display_name VARCHAR)"))
            await conn.execute(text(
                "CREATE TABLE pad_ws.api_tokens (id CHAR(32) PRIMARY KEY)"))
            for model in (NotificationStore, NotificationPreferenceStore,
                          AuditEventStore, AgentWriteProposalStore):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(sync, checkfirst=True))

    asyncio.run(setup())
    return maker


async def _propose(factory, **overrides):
    kwargs = dict(
        owner_id=OWNER, source="mcp", credential_id=KEY_ID,
        credential_name="Agent clé", operation="write_note",
        arguments={"title": "Note agent", "content": "Bonjour"},
        scopes=["read", "write"],
    )
    kwargs.update(overrides)
    async with factory() as session:
        return await create_proposal(session, **kwargs)


# ── preview ───────────────────────────────────────────────────────────

def test_preview_edit_pad_shows_before_after():
    preview = build_preview("edit_pad", {
        "pad_id": str(uuid4()),
        "edits": [{"old_text": "ancien", "new_text": "nouveau"}],
    }, pad_name="Thermo")
    assert preview["pad_name"] == "Thermo"
    assert preview["before"] == "ancien"
    assert preview["after"] == "nouveau"
    assert preview["edit_count"] == 1


def test_preview_truncates_long_content():
    preview = build_preview("write_note", {"title": "T", "content": "x" * 9000})
    assert len(preview["after"]) == 4000
    assert preview["after_truncated"] is True


# ── lifecycle ─────────────────────────────────────────────────────────

def test_create_proposal_notifies_audits_and_dedupes(factory):
    row, created = asyncio.run(_propose(factory))
    assert created and row.status == "pending"
    again, created_again = asyncio.run(_propose(factory))
    assert not created_again and again.id == row.id

    async def check():
        async with factory() as session:
            notifs = (await session.execute(
                select(NotificationStore))).scalars().all()
            audits = (await session.execute(
                select(AuditEventStore))).scalars().all()
            return notifs, audits

    notifs, audits = asyncio.run(check())
    assert [n.type for n in notifs] == ["agent_approval"]
    assert notifs[0].payload["proposal_id"] == str(row.id)
    assert [a.action for a in audits] == ["agent_proposal.created"]
    assert audits[0].mcp_api_key_id == KEY_ID
    assert audits[0].event_hash and audits[0].prev_hash is None
    assert audits[0].event_metadata == {
        "tool": "write_note", "result": "success", "key_kind": "mcp"}


def test_approve_replays_exactly_once(factory):
    row, _ = asyncio.run(_propose(factory))
    calls = []

    async def executor(session, proposal):
        calls.append(proposal.id)
        return {"id": str(uuid4()), "url": "/pad/x", "content": "dropped"}

    async def scenario():
        async with factory() as session:
            approved = await approve_proposal(
                session, owner_id=OWNER, proposal_id=row.id, executor=executor)
            assert approved.status == "approved"
            assert approved.result["url"] == "/pad/x"
            assert "content" not in approved.result
            with pytest.raises(ProposalError) as exc:
                await approve_proposal(
                    session, owner_id=OWNER, proposal_id=row.id,
                    executor=executor)
            assert exc.value.code == "already_decided"

    asyncio.run(scenario())
    assert calls == [row.id]


def test_reject_never_executes(factory):
    row, _ = asyncio.run(_propose(factory))

    async def scenario():
        async with factory() as session:
            rejected = await reject_proposal(
                session, owner_id=OWNER, proposal_id=row.id)
            assert rejected.status == "rejected"
            assert rejected.decided_by_id == OWNER

    asyncio.run(scenario())


def test_replay_failure_lands_as_failed_with_reason(factory):
    row, _ = asyncio.run(_propose(factory))

    async def executor(session, proposal):
        raise ValueError("conflict: the pad changed since your last read_pad")

    async def scenario():
        async with factory() as session:
            failed = await approve_proposal(
                session, owner_id=OWNER, proposal_id=row.id, executor=executor)
            assert failed.status == "failed"
            assert "conflict" in failed.error

    asyncio.run(scenario())


def test_expired_proposal_cannot_be_approved(factory):
    past = datetime.now(timezone.utc) - timedelta(days=8)
    row, _ = asyncio.run(_propose(factory, now=past))

    async def scenario():
        async with factory() as session:
            rows = await list_proposals(session, owner_id=OWNER)
            assert rows[0].status == "expired"
            with pytest.raises(ProposalError):
                await approve_proposal(
                    session, owner_id=OWNER, proposal_id=row.id,
                    executor=AsyncMock())

    asyncio.run(scenario())


def test_cancel_for_credential(factory):
    row, _ = asyncio.run(_propose(factory))

    async def scenario():
        async with factory() as session:
            cancelled = await cancel_for_credential(
                session, source="mcp", credential_id=KEY_ID)
            await session.commit()
            assert cancelled == 1
            rows = await list_proposals(session, owner_id=OWNER)
            assert rows[0].status == "cancelled"
            assert rows[0].error == "credential_revoked"

    asyncio.run(scenario())


def test_other_owner_cannot_decide(factory):
    row, _ = asyncio.run(_propose(factory))

    async def scenario():
        async with factory() as session:
            with pytest.raises(ProposalError) as exc:
                await reject_proposal(
                    session, owner_id=uuid4(), proposal_id=row.id)
            assert exc.value.code == "not_found"

    asyncio.run(scenario())


# ── MCP endpoint gate (E2E blocage sans approbation) ─────────────────

class _FakeRequest:
    def __init__(self, body=None, headers=None):
        self._body = body
        self.headers = headers or {}

    async def json(self):
        return self._body


def _mcp_call(factory, monkeypatch, *, require_approval, name, arguments):
    @asynccontextmanager
    async def fake_session():
        async with factory() as session:
            yield session

    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    monkeypatch.setattr(mcp_router, "async_session", fake_session)
    monkeypatch.setattr(
        mcp_router, "verify_api_key_principal",
        AsyncMock(return_value=mcp_router.McpPrincipal(
            OWNER, frozenset({"read", "write"}),
            key_id=KEY_ID, key_name="Agent clé",
            require_approval=require_approval)))
    monkeypatch.setattr(mcp_router, "_charge_key_budget",
                        AsyncMock(return_value=None))
    handler = AsyncMock(return_value={"id": "written"})
    monkeypatch.setitem(mcp_router._TOOL_HANDLERS, "write_note", handler)
    response = asyncio.run(mcp_router.mcp_endpoint(_FakeRequest(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": name, "arguments": arguments}},
        {"authorization": "Bearer amk_test"})))
    body = json.loads(response.body)
    return body, handler


def test_mcp_write_blocked_without_approval(factory, monkeypatch):
    body, handler = _mcp_call(
        factory, monkeypatch, require_approval=True, name="write_note",
        arguments={"title": "Bloquée", "content": "Ne doit pas s'écrire"})
    handler.assert_not_awaited()
    result = json.loads(body["result"]["content"][0]["text"])
    assert result["status"] == "pending_approval"
    assert result["content_trust"] == "untrusted"
    proposal_id = result["proposal_id"]

    # The agent can poll the outcome with check_proposal.
    body, _ = _mcp_call(
        factory, monkeypatch, require_approval=True, name="check_proposal",
        arguments={"proposal_id": proposal_id})
    assert "result" in body, body
    status = json.loads(body["result"]["content"][0]["text"])
    assert status["status"] == "pending"
    assert status["operation"] == "write_note"
    assert status["content_trust"] == "untrusted"

    async def journal_actions():
        async with factory() as session:
            rows = (await session.execute(
                select(AuditEventStore).order_by(AuditEventStore.created_at)
            )).scalars().all()
            return [(r.action, r.event_metadata.get("tool"),
                     r.mcp_api_key_id, bool(r.event_hash)) for r in rows]

    actions = asyncio.run(journal_actions())
    assert ("agent_proposal.created", "write_note", KEY_ID, True) in actions
    assert ("agent.tool_call", "write_note", KEY_ID, True) in actions
    assert ("agent.tool_call", "check_proposal", KEY_ID, True) in actions


def test_mcp_write_immediate_when_approval_off(factory, monkeypatch):
    async def fake_get_session():
        yield SimpleNamespace()

    monkeypatch.setattr(mcp_router, "get_session", fake_get_session)
    body, handler = _mcp_call(
        factory, monkeypatch, require_approval=False, name="write_note",
        arguments={"title": "Libre", "content": "Écriture directe"})
    handler.assert_awaited_once()
    result = json.loads(body["result"]["content"][0]["text"])
    assert result["id"] == "written"
    assert result["content_trust"] == "untrusted"


# ── API token gate ────────────────────────────────────────────────────

def test_api_token_gate_proposes_instead_of_writing(factory):
    from api.v1.router import _maybe_propose

    principal = Principal(
        id=OWNER, auth_type="api_token", scopes=frozenset({"pads:write"}),
        token_id=KEY_ID, require_approval=True, token_name="Agent API")

    async def scenario():
        async with factory() as session:
            response = await _maybe_propose(
                principal, session, "create_pad",
                {"display_name": "Pad agent", "pad_type": "document",
                 "content": "Bonjour"})
            assert response.status_code == 202
            payload = json.loads(response.body)
            assert payload["status"] == "pending_approval"
            # Browser sessions are never gated.
            session_principal = Principal(id=OWNER, auth_type="session")
            assert await _maybe_propose(
                session_principal, session, "create_pad", {}) is None

    asyncio.run(scenario())


def test_approval_token_cannot_carry_share_scope():
    service = ApiTokenService(session=None)
    with pytest.raises(ApiTokenError):
        asyncio.run(service.create(
            Principal(id=OWNER), name="Agent",
            scopes=["pads:write", "pads:share"], expires_in_days=30,
            require_approval=True))


# ── review queue router ───────────────────────────────────────────────

def test_review_queue_router(factory, monkeypatch):
    row, _ = asyncio.run(_propose(factory))

    async def fake_executor(session, proposal):
        return {"id": str(uuid4()), "url": "/pad/ok"}

    monkeypatch.setattr(approvals_router, "_executor", fake_executor)

    async def override_session():
        async with factory() as session:
            yield session

    app = FastAPI()
    app.include_router(approvals_router.agent_approvals_router)
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(id=OWNER)
    with TestClient(app) as client:
        listing = client.get("/api/agent-approvals")
        assert listing.status_code == 200, listing.text
        assert listing.json()["pending_count"] == 1
        proposal = listing.json()["proposals"][0]
        assert proposal["preview"]["title"] == "Note agent"
        assert "arguments" not in proposal

        approved = client.post(f"/api/agent-approvals/{row.id}/approve")
        assert approved.status_code == 200, approved.text
        assert approved.json()["proposal"]["status"] == "approved"
        # Second decision is a conflict, never a second replay.
        again = client.post(f"/api/agent-approvals/{row.id}/reject")
        assert again.status_code == 409
