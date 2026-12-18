"""#261 agent journal: per-key activity, export, chain, revocation."""

import csv
import io
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from application.agent_journal import (
    compute_event_hash, render_csv, sanitize_metadata, verify_chain,
)


def test_metadata_whitelist_drops_content_and_secrets():
    clean = sanitize_metadata({
        "tool": "edit_pad", "result": "success", "pad_id": "x",
        "content": "secret pad body", "arguments": {"q": "private"},
        "token": "amk_123", "prompt": "hello",
    })
    assert clean == {"tool": "edit_pad", "result": "success", "pad_id": "x"}


def test_hash_is_deterministic_and_sensitive_to_tampering():
    kwargs = dict(
        prev_hash=None, event_id=uuid4(),
        created_at=datetime(2026, 12, 18, tzinfo=timezone.utc),
        actor_user_id=uuid4(), api_token_id=None, mcp_api_key_id=uuid4(),
        action="agent.tool_call", resource_type="pad", resource_id=uuid4(),
        metadata={"tool": "edit_pad", "result": "success"},
    )
    first = compute_event_hash(**kwargs)
    assert first == compute_event_hash(**kwargs)
    tampered = {**kwargs, "metadata": {"tool": "edit_pad", "result": "error"}}
    assert compute_event_hash(**tampered) != first
    # Non-whitelisted metadata never enters the hash (nor the journal).
    noisy = {**kwargs, "metadata": {**kwargs["metadata"], "content": "x"}}
    assert compute_event_hash(**noisy) == first


def test_csv_export_has_no_secret_columns_and_escapes():
    entries = [{
        "at": "2026-12-18T00:00:00+00:00", "key_kind": "mcp", "key_id": "abc",
        "key_name": 'Agent, "quoted"', "tool": "edit_pad",
        "action": "agent.tool_call", "result": "success",
        "pad_id": "p1", "pad_title": "Note", "version_id": "v1",
        "diff_url": "/pad/p1?history=v1", "error_code": None,
        "prev_hash": None, "event_hash": "h" * 64, "id": "e1",
        "secret_hash": "must-not-appear",
    }]
    text = render_csv(entries)
    assert "must-not-appear" not in text
    rows = list(csv.DictReader(io.StringIO(text)))
    assert rows[0]["key_name"] == 'Agent, "quoted"'
    assert rows[0]["diff_url"] == "/pad/p1?history=v1"


def test_verify_chain_detects_broken_link():
    entries = [
        {"event_hash": "a" * 64, "prev_hash": None},
        {"event_hash": "b" * 64, "prev_hash": "a" * 64},
    ]
    assert verify_chain(entries)
    entries[1]["prev_hash"] = "c" * 64
    assert not verify_chain(entries)


@pytest.mark.integration
async def test_journal_per_key_export_chain_and_immediate_revocation(integration_session):
    from application.agent_journal import query_journal, record_agent_event
    from database.models import UserStore
    from routers.agent_journal_router import export_journal, get_journal
    from routers.mcp_keys_router import McpKeyCreate, create_key, revoke_key
    from services.mcp_api_key_service import verify_api_key_principal

    owner_id, other_id = uuid4(), uuid4()
    integration_session.add_all([
        UserStore(id=identity, username=f"journal-{identity}",
                  email=f"{identity}@example.test")
        for identity in (owner_id, other_id)
    ])
    await integration_session.commit()
    owner = SimpleNamespace(id=owner_id)

    created = json.loads((await create_key(
        McpKeyCreate(name="Journal agent", allow_write=True),
        owner, integration_session)).body)
    public_id = created["key"]["public_id"]
    principal = await verify_api_key_principal(integration_session, created["token"])
    assert principal is not None and principal.key_id is not None

    pad_id, version_id = uuid4(), uuid4()
    await record_agent_event(
        integration_session, owner_id=owner_id, key_kind="mcp",
        key_row_id=principal.key_id, tool="edit_pad", result="success",
        pad_id=pad_id, version_id=version_id)
    await record_agent_event(
        integration_session, owner_id=owner_id, key_kind="mcp",
        key_row_id=principal.key_id, tool="read_pad", result="denied",
        pad_id=pad_id, error_code="scope_denied")
    await integration_session.commit()

    body = json.loads((await get_journal(
        key_kind="mcp", key_id=public_id, result=None, since=None, until=None,
        limit=100, offset=0, user=owner, session=integration_session)).body)
    tools = [entry["tool"] for entry in body["entries"]]
    assert "edit_pad" in tools and "read_pad" in tools
    assert "mcp_key.created" in tools
    edit = next(e for e in body["entries"] if e["tool"] == "edit_pad")
    assert edit["key_name"] == "Journal agent"
    assert edit["diff_url"] == f"/pad/{pad_id}?history={version_id}"
    assert created["token"] not in json.dumps(body)
    assert "secret" not in json.dumps(body).lower().replace("secret_hash", "")

    denied = await query_journal(
        integration_session, owner_id, key_kind="mcp", key_id=public_id,
        result="denied")
    assert [e["tool"] for e in denied] == ["read_pad"]

    # Another owner sees nothing of this key.
    assert await query_journal(
        integration_session, other_id, key_kind="mcp", key_id=public_id) == []
    assert await query_journal(integration_session, other_id) == []

    # Export JSON + CSV, chain links oldest-first.
    exported = json.loads((await export_journal(
        format="json", key_kind="mcp", key_id=public_id, result=None,
        since=None, until=None, user=owner, session=integration_session)).body)
    assert exported["count"] == len(body["entries"])
    assert verify_chain(list(reversed(exported["entries"])))
    csv_response = await export_journal(
        format="csv", key_kind="mcp", key_id=public_id, result=None,
        since=None, until=None, user=owner, session=integration_session)
    csv_text = csv_response.body.decode("utf-8")
    assert "edit_pad" in csv_text and created["token"] not in csv_text
    assert "attachment" in csv_response.headers["content-disposition"]

    # One-click revocation: effective on the very next verification.
    await revoke_key(public_id, owner, integration_session)
    assert await verify_api_key_principal(
        integration_session, created["token"]) is None
    after = await query_journal(
        integration_session, owner_id, key_kind="mcp", key_id=public_id)
    assert after[0]["tool"] == "mcp_key.revoked"
    assert verify_chain(list(reversed(after)))
