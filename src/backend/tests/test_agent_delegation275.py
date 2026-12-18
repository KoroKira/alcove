"""#275 traceable agent delegation: bounded, expiring mandates.

Unit tests pin the mandate rules (subset scopes, capped budgets and
expiry, approval never dropped, opt-in, depth). Integration tests run
the real flows on PostgreSQL: an agent mints a delegate through the
MCP tool / API endpoint, escalation attempts are refused and
journaled, and revoking the mandant cascade-revokes the subtree.
"""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from application.agent_delegation import DelegationError, validate_mandate

NOW = datetime(2026, 12, 18, tzinfo=timezone.utc)


def _parent(**overrides):
    row = SimpleNamespace(
        scopes=["read", "write"],
        expires_at=NOW + timedelta(days=60),
        daily_call_limit=100,
        daily_write_limit=10,
        daily_pad_limit=5,
        require_approval=False,
        allow_delegation=True,
        delegation_depth=0,
        revoked_at=None,
        workspace_id=None,
    )
    for key, value in overrides.items():
        setattr(row, key, value)
    return row


def _mandate(parent, **overrides):
    kwargs = dict(
        scopes=["read"],
        expires_at=NOW + timedelta(days=7),
        limits={"daily_call_limit": 50, "daily_write_limit": 5,
                "daily_pad_limit": 2},
        require_approval=None,
        allow_delegation=False,
        now=NOW,
    )
    kwargs.update(overrides)
    return validate_mandate(parent, **kwargs)


def test_valid_mandate_is_narrower_and_inherits_binding():
    workspace_id = uuid4()
    mandate = _mandate(_parent(workspace_id=workspace_id,
                               require_approval=True))
    assert mandate["scopes"] == ["read"]
    assert mandate["delegation_depth"] == 1
    assert mandate["workspace_id"] == workspace_id
    # Approval mode is inherited even when not requested explicitly.
    assert mandate["require_approval"] is True


@pytest.mark.parametrize("overrides,code", [
    ({"scopes": ["read", "admin"]}, "scope_escalation"),
    ({"scopes": []}, "scope_escalation"),
    ({"limits": {"daily_call_limit": 101, "daily_write_limit": 5,
                 "daily_pad_limit": 2}}, "budget_escalation"),
    # Unlimited delegate under a capped mandant is an escalation.
    ({"limits": {"daily_call_limit": None, "daily_write_limit": 5,
                 "daily_pad_limit": 2}}, "budget_escalation"),
    ({"expires_at": NOW + timedelta(days=61)}, "expiry_escalation"),
    ({"expires_at": None}, "expiry_escalation"),
    ({"expires_at": NOW - timedelta(days=1)}, "expiry_escalation"),
])
def test_escalation_is_refused(overrides, code):
    with pytest.raises(DelegationError) as caught:
        _mandate(_parent(), **overrides)
    assert caught.value.code == code


def test_scope_escalation_from_readonly_parent():
    with pytest.raises(DelegationError) as caught:
        _mandate(_parent(scopes=["read"]), scopes=["read", "write"])
    assert caught.value.code == "scope_escalation"


def test_delegation_is_opt_in_and_depth_capped():
    with pytest.raises(DelegationError) as caught:
        _mandate(_parent(allow_delegation=False))
    assert caught.value.code == "delegation_not_allowed"
    with pytest.raises(DelegationError) as caught:
        _mandate(_parent(delegation_depth=3))
    assert caught.value.code == "depth_exceeded"
    with pytest.raises(DelegationError) as caught:
        _mandate(_parent(revoked_at=NOW))
    assert caught.value.code == "parent_inactive"


def test_approval_cannot_be_dropped():
    with pytest.raises(DelegationError) as caught:
        _mandate(_parent(require_approval=True), require_approval=False)
    assert caught.value.code == "approval_dropped"


def test_unlimited_parent_allows_capped_or_unlimited_delegate():
    parent = _parent(daily_call_limit=None, daily_write_limit=None,
                     daily_pad_limit=None, expires_at=None)
    mandate = _mandate(parent, limits={
        "daily_call_limit": None, "daily_write_limit": 3,
        "daily_pad_limit": None})
    assert mandate["daily_write_limit"] == 3
    # Even under a non-expiring mandant the delegate itself expires.
    with pytest.raises(DelegationError):
        _mandate(parent, expires_at=NOW + timedelta(days=91))


@pytest.mark.integration
async def test_mcp_delegation_escalation_refused_and_cascade_revokes(
        integration_session):
    from application.agent_journal import query_journal, verify_chain
    from database.models import UserStore
    from routers.mcp_keys_router import (
        McpKeyCreate, McpKeyDelegate, create_key, delegate_key, revoke_key)
    from routers.mcp_router import _tool_delegate_key
    from services.mcp_api_key_service import (
        McpPrincipal, verify_api_key_principal)

    owner_id = uuid4()
    integration_session.add(UserStore(
        id=owner_id, username=f"delegate-{owner_id}",
        email=f"{owner_id}@example.test"))
    await integration_session.commit()
    owner = SimpleNamespace(id=owner_id)

    # Read-only parent, delegation opted in, capped budgets.
    created = json.loads((await create_key(
        McpKeyCreate(name="Mandant", allow_write=False, expires_days=60,
                     allow_delegation=True, daily_call_limit=100),
        owner, integration_session)).body)
    parent_public = created["key"]["public_id"]
    parent_token = created["token"]
    assert created["key"]["allow_delegation"] is True
    assert created["key"]["delegation_depth"] == 0

    principal = await verify_api_key_principal(
        integration_session, parent_token)
    assert principal is not None and principal.allow_delegation

    # The agent itself mints a narrower delegate through the MCP tool.
    minted = await _tool_delegate_key(
        {"name": "Sous-agent", "scopes": ["read"], "expires_days": 7,
         "daily_call_limit": 10}, principal)
    child_token = minted["token"]
    assert minted["delegation_depth"] == 1
    child = await verify_api_key_principal(integration_session, child_token)
    assert child is not None and child.scopes == {"read"}
    assert child.delegated_from_id == principal.key_id

    # Escalation: write scope from a read-only mandant is refused...
    with pytest.raises(ValueError, match="scope_escalation"):
        await _tool_delegate_key(
            {"name": "Escalade", "scopes": ["read", "write"]}, principal)
    # ...and so is a budget above the mandant's ceiling, via the
    # browser endpoint this time.
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as caught:
        await delegate_key(
            parent_public,
            McpKeyDelegate(name="Escalade budget", daily_call_limit=10_000),
            owner, integration_session)
    assert caught.value.status_code == 422

    # A grandchild under the child (child did not opt in) is refused.
    with pytest.raises(ValueError, match="delegation_not_allowed"):
        await _tool_delegate_key({"name": "Petit-fils"}, child)

    # Journal: mint + both refusals are chained under the mandant.
    entries = await query_journal(integration_session, owner_id, limit=50)
    actions = [entry["action"] for entry in entries]
    assert "mcp_key.delegated" in actions
    assert actions.count("mcp_key.delegation_denied") >= 2
    delegated = next(e for e in entries if e["action"] == "mcp_key.delegated")
    assert delegated["parent_key_id"] == parent_public
    assert delegated["delegation_depth"] == 1
    assert delegated["delegate_scopes"] == "read"
    assert verify_chain(list(reversed(entries)))

    # Revoking the mandant cascade-revokes the delegate immediately.
    revoked = json.loads((await revoke_key(
        parent_public, owner, integration_session)).body)
    assert revoked["cascade_count"] == 1
    assert await verify_api_key_principal(
        integration_session, child_token) is None
    entries = await query_journal(integration_session, owner_id, limit=50)
    cascade = [e for e in entries if e.get("revoked_via") == "cascade"]
    assert len(cascade) == 1
    assert cascade[0]["parent_key_id"] == parent_public
    assert verify_chain(list(reversed(entries)))


@pytest.mark.integration
async def test_api_token_self_delegation_and_cascade(integration_session):
    from api.v1.router import delegate_api_token
    from api.v1.schemas import ApiTokenDelegateRequest
    from application.agent_journal import query_journal
    from application.api_tokens import ApiTokenService
    from application.principal import Principal
    from database.models import UserStore
    from fastapi import HTTPException

    owner_id = uuid4()
    integration_session.add(UserStore(
        id=owner_id, username=f"delegate-api-{owner_id}",
        email=f"{owner_id}@example.test", roles=[]))
    await integration_session.commit()
    service = ApiTokenService(integration_session)
    session_principal = Principal(id=owner_id, auth_type="session")
    parent, parent_raw = await service.create(
        session_principal, name="Mandant API",
        scopes=["pads:read", "search:read"], expires_in_days=60,
        daily_call_limit=50, allow_delegation=True)

    # The token delegates from itself through the HTTP boundary.
    token_principal = await service.authenticate(parent_raw)
    assert token_principal is not None and token_principal.allow_delegation
    created = await delegate_api_token(
        parent.id,
        ApiTokenDelegateRequest(
            name="Sous-token", scopes=["pads:read"], expires_in_days=7,
            daily_call_limit=10),
        token_principal, integration_session)
    assert created["delegation_depth"] == 1
    assert created["delegated_from_id"] == parent.id
    child_principal = await service.authenticate(created["token"])
    assert child_principal is not None
    assert child_principal.scopes == {"pads:read"}
    assert child_principal.delegated_from_id == parent.id

    # Escalation: a scope the mandant does not hold.
    with pytest.raises(HTTPException) as caught:
        await delegate_api_token(
            parent.id,
            ApiTokenDelegateRequest(
                name="Escalade", scopes=["pads:read", "pads:write"]),
            token_principal, integration_session)
    assert caught.value.status_code == 422
    assert caught.value.detail["code"] == "scope_escalation"

    # A token cannot delegate from another token.
    with pytest.raises(HTTPException) as caught:
        await delegate_api_token(
            uuid4(), ApiTokenDelegateRequest(name="Autre"),
            token_principal, integration_session)
    assert caught.value.status_code == 403

    # Narrowing the mandant below the delegate is refused up front.
    from application.api_tokens import ApiTokenError
    with pytest.raises(ApiTokenError):
        await service.update_budgets(
            session_principal, parent.id, {"daily_call_limit": 5})

    # Cascade: revoking the mandant kills the delegate at once.
    assert await service.revoke(session_principal, parent.id)
    assert await service.authenticate(created["token"]) is None
    entries = await query_journal(integration_session, owner_id, limit=50)
    actions = [entry["action"] for entry in entries]
    assert "api_token.delegated" in actions
    assert "api_token.delegation_denied" in actions
    assert any(e.get("revoked_via") == "cascade" for e in entries)
    assert any(e.get("cascade_count") == 1 for e in entries)



def test_delegate_tool_only_in_opted_in_key_catalog(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock, MagicMock

    import routers.mcp_router as mcp_router

    class FakeRequest:
        def __init__(self, headers):
            self.headers = headers

        async def json(self):
            return {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}

    @asynccontextmanager
    async def fake_session():
        yield MagicMock()

    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    monkeypatch.setattr(mcp_router, "async_session", fake_session)
    headers = {"authorization": "Bearer test"}

    def catalog(principal):
        monkeypatch.setattr(
            mcp_router, "verify_api_key_principal",
            AsyncMock(return_value=principal))
        response = asyncio.run(mcp_router.mcp_endpoint(FakeRequest(headers)))
        return {tool["name"]
                for tool in json.loads(response.body)["result"]["tools"]}

    opted_in = mcp_router.McpPrincipal(
        uuid4(), frozenset({"read"}), key_id=uuid4(), allow_delegation=True)
    assert "delegate_key" in catalog(opted_in)
    not_opted = mcp_router.McpPrincipal(
        uuid4(), frozenset({"read"}), key_id=uuid4())
    assert "delegate_key" not in catalog(not_opted)
