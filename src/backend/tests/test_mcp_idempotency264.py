"""Idempotent MCP/API writes (#264): retry without duplicate.

Unit layer: tool catalogue + argument validation.
Integration layer (real PostgreSQL): the JSON-RPC dispatch itself —
double call, payload conflict, expiry, concurrency, credential scope —
plus the shared reservation service behind the versioned-API writes.
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

import routers.mcp_router as mcp


# ── catalogue / validation (no database) ───────────────────────────────────

def test_only_write_tools_accept_an_idempotency_key():
    for tool in mcp._TOOLS:
        has_key = "idempotency_key" in tool["inputSchema"]["properties"]
        assert has_key is (tool["name"] in mcp._WRITE_TOOLS), tool["name"]
        assert "idempotency_key" not in tool["inputSchema"].get("required", [])
    assert mcp._WRITE_TOOLS == {"create_pad_from_template", "write_note", "append_to_pad", "edit_pad", "organize_pad", "replace_pad", "archive_pad", "restore_archived_pad", "restore_pad_version", "revoke_pad_sharing", "batch_pads", "rename_folder", "delete_folder"}
    assert mcp._WRITE_TOOLS.isdisjoint(mcp._READ_TOOLS)


@pytest.mark.parametrize("name,args,ok", [
    ("write_note", {"title": "T", "content": "x", "idempotency_key": "k-1"}, True),
    ("write_note", {"title": "T", "content": "x"}, True),  # optional: unchanged
    ("write_note", {"title": "T", "content": "x", "idempotency_key": ""}, False),
    ("write_note", {"title": "T", "content": "x", "idempotency_key": "   "}, False),
    ("write_note", {"title": "T", "content": "x", "idempotency_key": "k" * 201}, False),
    ("write_note", {"title": "T", "content": "x", "idempotency_key": 42}, False),
    ("append_to_pad", {"pad_id": str(uuid4()), "content": "hi",
                       "expected_updated_at": "2026-01-01T00:00:00+00:00",
                       "idempotency_key": "k"}, True),
    ("edit_pad", {"pad_id": str(uuid4()), "edits": [{"old_text": "a", "new_text": "b"}],
                  "expected_updated_at": "2026-01-01T00:00:00+00:00", "confirm": True,
                  "idempotency_key": "k"}, True),
    ("organize_pad", {"pad_id": str(uuid4()), "folder": "Projets",
                      "expected_updated_at": "2026-01-01T00:00:00+00:00",
                      "idempotency_key": "k"}, True),
    ("search_pads", {"query": "x", "idempotency_key": "k"}, False),  # reads: no key
])
def test_idempotency_argument_validation(name, args, ok):
    assert mcp._valid_tool_arguments(name, args) is ok


def test_ttl_is_bounded_and_hash_is_stable():
    from application.idempotency import IDEMPOTENCY_TTL, request_hash

    assert IDEMPOTENCY_TTL == timedelta(days=7)
    assert request_hash({"b": 1, "a": [2]}) == request_hash({"a": [2], "b": 1})
    assert request_hash({"a": 1}) != request_hash({"a": 2})


# ── dispatch against real PostgreSQL ───────────────────────────────────────

class _FakeRequest:
    def __init__(self, body, headers=None):
        self._body = body
        self.headers = headers or {}

    async def json(self):
        return self._body


def _call_body(name, arguments):
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": arguments}}


def _result(response):
    payload = json.loads(response.body)
    assert "error" not in payload, payload
    return json.loads(payload["result"]["content"][0]["text"])


def _error(response):
    payload = json.loads(response.body)
    assert "error" in payload, payload
    return payload["error"]


@pytest.fixture
def mcp_dispatch(integration_engine, monkeypatch):
    """Real dispatch + real DB; only auth/budget/canvas-worker stubbed."""
    factory = async_sessionmaker(integration_engine, expire_on_commit=False)
    holder = {"principal": None, "budget_calls": 0}

    async def resolve(_request):
        return holder["principal"]

    async def no_budget(_principal, _name, _rpc_id, _arguments=None):
        holder["budget_calls"] += 1
        return None

    async def get_session():
        async with factory() as session:
            yield session

    class _Worker:
        async def stop_processing_pad(self, *_a, **_k):
            return None

    async def _instance():
        return _Worker()

    import workers.canvas_worker as cw
    monkeypatch.setattr(cw.CanvasWorker, "get_instance", staticmethod(_instance))
    monkeypatch.setattr(mcp, "oauth_settings", lambda: None)
    monkeypatch.setattr(mcp, "_resolve_principal", resolve)
    monkeypatch.setattr(mcp, "_charge_key_budget", no_budget)
    monkeypatch.setattr(mcp, "async_session", factory)
    monkeypatch.setattr(mcp, "get_session", get_session)

    async def call(name, arguments, *, owner, key_id=None, headers=None,
                   require_approval=False):
        holder["principal"] = mcp.McpPrincipal(
            owner, frozenset({"read", "write"}), key_id=key_id,
            key_name="Idempotency agent", require_approval=require_approval)
        return await mcp.mcp_endpoint(
            _FakeRequest(_call_body(name, arguments), headers))

    call.holder = holder
    return call


async def _user(session, label="o"):
    from database.models import UserStore
    uid = uuid4()
    session.add(UserStore(id=uid, username=f"{label}-{uid}", email=f"{uid}@example.test"))
    await session.commit()
    return uid


async def _pad_count(session, owner):
    from database.models import PadStore
    session.expire_all()
    rows = (await session.execute(
        select(PadStore).where(PadStore.owner_id == owner))).scalars().all()
    return rows


@pytest.mark.integration
async def test_write_note_retry_replays_without_duplicate_or_budget(
        integration_session, mcp_dispatch):
    owner, key_id = await _user(integration_session), uuid4()
    args = {"title": "Retry", "content": "corps", "idempotency_key": "op-1"}
    first = _result(await mcp_dispatch("write_note", args, owner=owner, key_id=key_id))
    second_response = await mcp_dispatch("write_note", args, owner=owner, key_id=key_id)
    second = _result(second_response)
    assert second == first  # same pad_id, same everything
    assert second_response.headers.get("idempotent-replay") == "true"
    assert len(await _pad_count(integration_session, owner)) == 1
    assert mcp_dispatch.holder["budget_calls"] == 1  # replay is not re-charged

    # Same key, different payload: explicit conflict, nothing created.
    conflict = _error(await mcp_dispatch(
        "write_note", {**args, "content": "autre"}, owner=owner, key_id=key_id))
    assert conflict["code"] == -32009
    assert "different request" in conflict["message"]
    assert len(await _pad_count(integration_session, owner)) == 1

    # Without a key the historical behaviour is unchanged: a new pad.
    _result(await mcp_dispatch(
        "write_note", {"title": "Retry", "content": "corps"},
        owner=owner, key_id=key_id))
    assert len(await _pad_count(integration_session, owner)) == 2


@pytest.mark.integration
async def test_key_is_scoped_per_api_key_and_header_works(
        integration_session, mcp_dispatch):
    owner = await _user(integration_session)
    args = {"title": "Scope", "content": "x", "idempotency_key": "same-string"}
    one = _result(await mcp_dispatch("write_note", args, owner=owner, key_id=uuid4()))
    two = _result(await mcp_dispatch("write_note", args, owner=owner, key_id=uuid4()))
    assert one["pad_id"] != two["pad_id"]  # two credentials, two operations

    header_args = {"title": "Header", "content": "y"}
    headers = {"idempotency-key": "hdr-1"}
    first = _result(await mcp_dispatch(
        "write_note", header_args, owner=owner, key_id=uuid4(), headers=headers))
    # Header scope is the credential too: reuse the same key id via a
    # second dispatch with an identical principal is covered above;
    # here the same header under the user scope replays.
    replay = _result(await mcp_dispatch(
        "write_note", header_args, owner=owner, headers=headers))
    again = _result(await mcp_dispatch(
        "write_note", header_args, owner=owner, headers=headers))
    assert replay == again and replay["pad_id"] != first["pad_id"]


@pytest.mark.integration
async def test_expired_key_can_be_reused(integration_session, mcp_dispatch):
    from database.models import IdempotencyRecordStore
    owner, key_id = await _user(integration_session), uuid4()
    args = {"title": "Expire", "content": "x", "idempotency_key": "op-exp"}
    first = _result(await mcp_dispatch("write_note", args, owner=owner, key_id=key_id))
    await integration_session.execute(
        update(IdempotencyRecordStore)
        .where(IdempotencyRecordStore.principal_id == owner)
        .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
    await integration_session.commit()
    second = _result(await mcp_dispatch("write_note", args, owner=owner, key_id=key_id))
    assert second["pad_id"] != first["pad_id"]  # expired: a new operation
    assert len(await _pad_count(integration_session, owner)) == 2


@pytest.mark.integration
async def test_concurrent_same_key_creates_one_pad(
        integration_session, mcp_dispatch):
    owner, key_id = await _user(integration_session), uuid4()
    args = {"title": "Race", "content": "x", "idempotency_key": "op-race"}
    responses = await asyncio.gather(
        mcp_dispatch("write_note", args, owner=owner, key_id=key_id),
        mcp_dispatch("write_note", args, owner=owner, key_id=key_id),
    )
    outcomes = []
    for response in responses:
        payload = json.loads(response.body)
        if "error" in payload:
            outcomes.append(("conflict", payload["error"]["code"]))
        else:
            outcomes.append(("ok", _result(response)["pad_id"]))
    assert len(await _pad_count(integration_session, owner)) == 1
    assert any(kind == "ok" for kind, _ in outcomes)
    # The loser either replays the winner or gets the explicit
    # in-progress conflict; it never creates a second pad.
    assert all(kind == "ok" or code == -32009 for kind, code in outcomes)
    # A later retry always replays the winner.
    retry = _result(await mcp_dispatch("write_note", args, owner=owner, key_id=key_id))
    assert retry["pad_id"] in {value for kind, value in outcomes if kind == "ok"}


@pytest.mark.integration
async def test_append_edit_organize_retries_do_not_double_apply(
        integration_session, mcp_dispatch):
    from application.membership import MembershipService
    from database.models import PadStore
    from database.models.version_model import PadVersion
    owner, key_id = await _user(integration_session), uuid4()
    pad = PadStore(id=uuid4(), owner_id=owner, display_name="Journal",
                   data={"content": "Ligne 1", "format": "markdown"},
                   pad_type="document", sharing_policy="private", whitelist=[])
    integration_session.add(pad)
    await integration_session.flush()
    await MembershipService(integration_session).ensure_owner(pad.id, owner)
    await integration_session.commit()
    pad_id = pad.id
    read = await mcp._tool_read_pad({"pad_id": str(pad_id)}, owner, integration_session)

    append = {"pad_id": str(pad_id), "content": "Ligne 2",
              "expected_updated_at": read["updated_at"], "idempotency_key": "app-1"}
    first = _result(await mcp_dispatch("append_to_pad", append, owner=owner, key_id=key_id))
    replay = _result(await mcp_dispatch("append_to_pad", append, owner=owner, key_id=key_id))
    assert replay == first  # stale expected_updated_at replays, no conflict
    integration_session.expire_all()
    after = await mcp._tool_read_pad({"pad_id": str(pad_id)}, owner, integration_session)
    assert after["content"] == "Ligne 1\n\nLigne 2\n"  # appended exactly once

    edit = {"pad_id": str(pad_id), "confirm": True,
            "edits": [{"old_text": "Ligne 2", "new_text": "Ligne deux"}],
            "expected_updated_at": after["updated_at"], "idempotency_key": "edit-1"}
    edited = _result(await mcp_dispatch("edit_pad", edit, owner=owner, key_id=key_id))
    assert _result(await mcp_dispatch("edit_pad", edit, owner=owner, key_id=key_id)) == edited
    versions = (await integration_session.execute(
        select(PadVersion).where(PadVersion.pad_id == pad_id))).scalars().all()
    assert len(versions) == 2  # append + edit snapshots; no second snapshot on replay

    integration_session.expire_all()
    current = await mcp._tool_read_pad({"pad_id": str(pad_id)}, owner, integration_session)
    organize = {"pad_id": str(pad_id), "folder": "Projets", "add_tags": ["ia"],
                "expected_updated_at": current["updated_at"],
                "idempotency_key": "org-1"}
    organized = _result(await mcp_dispatch(
        "organize_pad", organize, owner=owner, key_id=key_id))
    assert _result(await mcp_dispatch(
        "organize_pad", organize, owner=owner, key_id=key_id)) == organized
    integration_session.expire_all()
    final = await mcp._tool_read_pad({"pad_id": str(pad_id)}, owner, integration_session)
    assert final["folder"] == "Projets" and final["tags"] == ["ia"]
    assert final["content"] == "Ligne 1\n\nLigne deux\n"


@pytest.mark.integration
async def test_refused_write_releases_the_key(integration_session, mcp_dispatch):
    owner, key_id = await _user(integration_session), uuid4()
    missing = str(uuid4())
    args = {"pad_id": missing, "content": "x",
            "expected_updated_at": datetime.now(timezone.utc).isoformat(),
            "idempotency_key": "app-missing"}
    error = _error(await mcp_dispatch("append_to_pad", args, owner=owner, key_id=key_id))
    assert "not found" in error["message"]
    # Not an idempotency conflict on retry: the key was released, the
    # same refusal comes back (a corrected call could reuse the key).
    error = _error(await mcp_dispatch("append_to_pad", args, owner=owner, key_id=key_id))
    assert "not found" in error["message"]


@pytest.mark.integration
async def test_api_pad_writes_scope_and_expiry(integration_session):
    """The versioned-API path shares the reservation service (#264)."""
    from application.pad_writes import PadWriteService
    from application.principal import Principal
    from database.models import IdempotencyRecordStore
    from application.api_tokens import ApiTokenService
    owner = await _user(integration_session)
    writes = PadWriteService(integration_session)
    session_principal = Principal(id=owner)
    row_a, _ = await ApiTokenService(integration_session).create(
        session_principal, name="a", scopes=["pads:write"], expires_in_days=30)
    row_b, _ = await ApiTokenService(integration_session).create(
        session_principal, name="b", scopes=["pads:write"], expires_in_days=30)
    token_a = Principal(id=owner, auth_type="api_token", token_id=row_a.id)
    token_b = Principal(id=owner, auth_type="api_token", token_id=row_b.id)
    kwargs = dict(display_name="API", pad_type="document", content="x",
                  idempotency_key="api-1")
    first, replayed = await writes.create_pad(token_a, **kwargs)
    again, replayed_again = await writes.create_pad(token_a, **kwargs)
    other, _ = await writes.create_pad(token_b, **kwargs)
    assert replayed is False and replayed_again is True
    assert again["id"] == first["id"] and other["id"] != first["id"]

    await integration_session.execute(
        update(IdempotencyRecordStore)
        .where(IdempotencyRecordStore.principal_id == owner)
        .values(expires_at=datetime.now(timezone.utc) - timedelta(days=1)))
    await integration_session.commit()
    fresh, replayed_fresh = await writes.create_pad(token_a, **kwargs)
    assert replayed_fresh is False and fresh["id"] != first["id"]


@pytest.mark.integration
async def test_approval_proposal_retry_replays_pending_without_duplicate(
        integration_session, mcp_dispatch):
    """#260 x #264: pending approval is the idempotent first result."""
    from database.models.agent_proposal_model import AgentWriteProposalStore
    from services.mcp_api_key_service import create_api_key

    owner = await _user(integration_session)
    _token, key_row = await create_api_key(
        integration_session, owner, name="Approval agent",
        scopes=("read", "write"), require_approval=True)
    key_id = key_row.id
    args = {"title": "À approuver", "content": "x",
            "idempotency_key": "approval-op-1"}
    first = _result(await mcp_dispatch(
        "write_note", args, owner=owner, key_id=key_id,
        require_approval=True))
    second_response = await mcp_dispatch(
        "write_note", args, owner=owner, key_id=key_id,
        require_approval=True)
    second = _result(second_response)
    assert first["status"] == "pending_approval"
    assert second == first
    assert second_response.headers.get("idempotent-replay") == "true"
    assert mcp_dispatch.holder["budget_calls"] == 1
    proposals = (await integration_session.execute(
        select(AgentWriteProposalStore).where(
            AgentWriteProposalStore.owner_id == owner))).scalars().all()
    assert len(proposals) == 1
    assert proposals[0].status == "pending"
    assert await _pad_count(integration_session, owner) == []
