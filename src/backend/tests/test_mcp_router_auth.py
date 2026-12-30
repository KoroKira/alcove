"""Tests for mcp_router's auth surface : _resolve_user_id and the
initialize/ping/tools-list/tools-call dispatch around it.

No real DB or HTTP server : the endpoint function is called directly with a
tiny fake Request, and the DB-touching bits (async_session, verify_api_key_principal,
get_session, tool handlers) are monkeypatched — same boundary the service
tests already cover in test_mcp_api_key_service.py.
"""
import asyncio
import inspect
import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

import routers.mcp_router as mcp_router
from routers.auth_router import DEV_USER_ID


class _FakeRequest:
    def __init__(self, body=None, headers=None):
        self._body = body
        self.headers = headers or {}

    async def json(self):
        return self._body


@asynccontextmanager
async def _fake_async_session():
    yield MagicMock()


async def _fake_get_session():
    yield MagicMock()


# ── _resolve_user_id ─────────────────────────────────────────────────────────

def test_dev_mode_resolves_fixed_dev_user_without_any_token(monkeypatch):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", True)
    request = _FakeRequest(headers={})

    user_id = asyncio.run(mcp_router._resolve_user_id(request))

    assert user_id == UUID(DEV_USER_ID)


def test_prod_mode_missing_authorization_header_rejected(monkeypatch):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    verify = AsyncMock()
    monkeypatch.setattr(mcp_router, "verify_api_key_principal", verify)
    request = _FakeRequest(headers={})

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(mcp_router._resolve_user_id(request))

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail["code"] == "auth_required"
    verify.assert_not_called()


def test_prod_mode_non_bearer_scheme_rejected(monkeypatch):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    request = _FakeRequest(headers={"authorization": "Basic dXNlcjpwYXNz"})

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(mcp_router._resolve_user_id(request))

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail["code"] == "auth_required"


def test_prod_mode_invalid_token_rejected(monkeypatch):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    monkeypatch.setattr(mcp_router, "async_session", _fake_async_session)
    monkeypatch.setattr(mcp_router, "verify_api_key_principal", AsyncMock(return_value=None))
    request = _FakeRequest(headers={"authorization": "Bearer amk_bad_bad"})

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(mcp_router._resolve_user_id(request))

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail["code"] == "auth_invalid"


def test_prod_mode_valid_token_resolves_owner_id(monkeypatch):
    owner = uuid4()
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    monkeypatch.setattr(mcp_router, "async_session", _fake_async_session)
    monkeypatch.setattr(mcp_router, "verify_api_key_principal", AsyncMock(return_value=mcp_router.McpPrincipal(owner, frozenset({"read", "write"}))))
    request = _FakeRequest(headers={"authorization": "Bearer amk_x_y"})

    resolved = asyncio.run(mcp_router._resolve_user_id(request))

    assert resolved == owner


@pytest.mark.parametrize("header", ["bearer amk_x_y", "BEARER amk_x_y", "BeArEr amk_x_y"])
def test_prod_mode_bearer_scheme_is_case_insensitive(monkeypatch, header):
    owner = uuid4()
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    monkeypatch.setattr(mcp_router, "async_session", _fake_async_session)
    verify = AsyncMock(return_value=mcp_router.McpPrincipal(owner, frozenset({"read", "write"})))
    monkeypatch.setattr(mcp_router, "verify_api_key_principal", verify)
    request = _FakeRequest(headers={"authorization": header})

    resolved = asyncio.run(mcp_router._resolve_user_id(request))

    assert resolved == owner
    assert verify.await_args.args[1] == "amk_x_y"


def test_prod_mode_extra_whitespace_around_token_is_tolerated(monkeypatch):
    # "Bearer  amk_x_y" (two spaces) : partition(" ") only eats the first
    # one, leaving a leading space on `token` — verify_api_key_principal's own
    # token.strip() must still parse it correctly rather than rejecting a
    # token that merely has incidental whitespace around it.
    owner = uuid4()
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    monkeypatch.setattr(mcp_router, "async_session", _fake_async_session)
    verify = AsyncMock(return_value=mcp_router.McpPrincipal(owner, frozenset({"read", "write"})))
    monkeypatch.setattr(mcp_router, "verify_api_key_principal", verify)
    request = _FakeRequest(headers={"authorization": "Bearer  amk_x_y"})

    resolved = asyncio.run(mcp_router._resolve_user_id(request))

    assert resolved == owner


def test_prod_mode_empty_authorization_header_rejected(monkeypatch):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    request = _FakeRequest(headers={"authorization": ""})

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(mcp_router._resolve_user_id(request))

    assert exc_info.value.detail["code"] == "auth_required"


def test_prod_mode_bearer_with_no_token_rejected(monkeypatch):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    request = _FakeRequest(headers={"authorization": "Bearer"})

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(mcp_router._resolve_user_id(request))

    assert exc_info.value.detail["code"] == "auth_required"


# ── endpoint dispatch : initialize / ping / tools-list stay open ────────────

@pytest.mark.parametrize("method", ["initialize", "ping"])
def test_lifecycle_methods_work_without_auth_in_prod_mode(monkeypatch, method):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    request = _FakeRequest({"jsonrpc": "2.0", "id": 1, "method": method, "params": {}})

    response = asyncio.run(mcp_router.mcp_endpoint(request))
    body = json.loads(response.body)

    assert response.status_code == 200
    assert "error" not in body


def test_tools_list_works_without_auth_in_prod_mode(monkeypatch):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    request = _FakeRequest({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})

    response = asyncio.run(mcp_router.mcp_endpoint(request))
    body = json.loads(response.body)

    assert response.status_code == 200
    names = {t["name"] for t in body["result"]["tools"]}
    assert names == {
        "count_exact_occurrences",
        "list_templates", "search_pads", "read_pad", "list_recent", "list_pads", "workspace_overview",
        "review_queue", "similar_pads", "daily_digest", "read_pad_comments",
        "list_workspaces", "check_proposal",
        "create_pad_from_template", "write_note", "append_to_pad", "edit_pad", "organize_pad",
        "replace_pad", "archive_pad", "restore_archived_pad",
        "list_pad_versions", "read_pad_version", "restore_pad_version",
        "list_pad_sharing", "revoke_pad_sharing",
        "batch_pads", "rename_folder", "delete_folder",
    }


def test_tools_list_unaffected_by_dev_mode_either(monkeypatch):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", True)
    request = _FakeRequest({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})

    response = asyncio.run(mcp_router.mcp_endpoint(request))
    body = json.loads(response.body)

    assert len(body["result"]["tools"]) == 29  # + list_templates and create_pad_from_template (#469)


# ── endpoint dispatch : tools/call requires and uses auth ───────────────────

def test_tools_call_without_token_in_prod_mode_returns_jsonrpc_auth_error(monkeypatch):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    request = _FakeRequest({
        "jsonrpc": "2.0", "id": 7, "method": "tools/call",
        "params": {"name": "list_recent", "arguments": {}},
    })

    response = asyncio.run(mcp_router.mcp_endpoint(request))
    body = json.loads(response.body)

    assert response.status_code == 200
    assert body["error"]["code"] == -32001


def test_tools_call_with_valid_token_dispatches_with_resolved_owner(monkeypatch):
    owner = uuid4()
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    monkeypatch.setattr(mcp_router, "async_session", _fake_async_session)
    monkeypatch.setattr(mcp_router, "verify_api_key_principal", AsyncMock(return_value=mcp_router.McpPrincipal(owner, frozenset({"read", "write"}))))
    monkeypatch.setattr(mcp_router, "get_session", _fake_get_session)

    captured = {}

    async def fake_handler(args, user_id, session, bound_workspace_id=None):
        captured["user_id"] = user_id
        return {"ok": True}

    monkeypatch.setitem(mcp_router._TOOL_HANDLERS, "list_recent", fake_handler)

    request = _FakeRequest({
        "jsonrpc": "2.0", "id": 7, "method": "tools/call",
        "params": {"name": "list_recent", "arguments": {}},
    }, headers={"authorization": "Bearer amk_x_y"})

    response = asyncio.run(mcp_router.mcp_endpoint(request))
    body = json.loads(response.body)

    assert response.status_code == 200
    assert body["result"]["isError"] is False
    assert captured["user_id"] == owner


def test_dev_mode_tools_call_still_uses_dev_user_id_unchanged(monkeypatch):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", True)
    monkeypatch.setattr(mcp_router, "get_session", _fake_get_session)

    captured = {}

    async def fake_handler(args, user_id, session, bound_workspace_id=None):
        captured["user_id"] = user_id
        return {"ok": True}

    monkeypatch.setitem(mcp_router._TOOL_HANDLERS, "list_recent", fake_handler)

    request = _FakeRequest({
        "jsonrpc": "2.0", "id": 7, "method": "tools/call",
        "params": {"name": "list_recent", "arguments": {}},
    }, headers={})

    response = asyncio.run(mcp_router.mcp_endpoint(request))
    body = json.loads(response.body)

    assert response.status_code == 200
    assert body["result"]["isError"] is False
    assert captured["user_id"] == UUID(DEV_USER_ID)


def test_readonly_key_catalog_and_direct_write_are_both_fenced(monkeypatch):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    monkeypatch.setattr(mcp_router, "async_session", _fake_async_session)
    monkeypatch.setattr(mcp_router, "verify_api_key_principal", AsyncMock(return_value=
                        mcp_router.McpPrincipal(uuid4(), frozenset({"read"}))))
    handler = AsyncMock()
    monkeypatch.setitem(mcp_router._TOOL_HANDLERS, "write_note", handler)
    headers = {"authorization": "Bearer synthetic-readonly"}
    listed = asyncio.run(mcp_router.mcp_endpoint(_FakeRequest({"jsonrpc": "2.0", "id": 1,
                  "method": "tools/list"}, headers)))
    tools = json.loads(listed.body)["result"]["tools"]
    assert {tool["name"] for tool in tools} == {
        "count_exact_occurrences",
        "list_templates", "search_pads", "read_pad", "list_recent", "list_pads", "workspace_overview",
        "review_queue", "similar_pads", "daily_digest", "read_pad_comments",
        "list_workspaces", "check_proposal",
        "list_pad_versions", "read_pad_version", "list_pad_sharing",
    }
    assert all(tool["annotations"]["readOnlyHint"] for tool in tools)
    called = asyncio.run(mcp_router.mcp_endpoint(_FakeRequest({"jsonrpc": "2.0", "id": 2,
                  "method": "tools/call", "params": {"name": "write_note", "arguments": {
                      "title": "Forbidden", "content": "Never persist"}}}, headers)))
    assert json.loads(called.body)["error"]["code"] == -32003
    handler.assert_not_awaited()


def test_write_only_key_catalog_exposes_only_write_tool(monkeypatch):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    monkeypatch.setattr(mcp_router, "async_session", _fake_async_session)
    monkeypatch.setattr(mcp_router, "verify_api_key_principal", AsyncMock(return_value=
                        mcp_router.McpPrincipal(uuid4(), frozenset({"write"}))))
    response = asyncio.run(mcp_router.mcp_endpoint(_FakeRequest(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        {"authorization": "Bearer synthetic-writeonly"},
    )))
    tools = json.loads(response.body)["result"]["tools"]
    assert {tool["name"] for tool in tools} == {"create_pad_from_template", "write_note", "append_to_pad", "edit_pad", "organize_pad", "replace_pad", "archive_pad", "restore_archived_pad", "restore_pad_version", "revoke_pad_sharing", "batch_pads", "rename_folder", "delete_folder"}
    assert tools[0]["annotations"]["readOnlyHint"] is False


@pytest.mark.parametrize("arguments", [
    {"title": "valid", "content": "body", "owner_id": str(uuid4())},
    {"title": "valid", "content": 123},
    {"title": "x" * 101, "content": "body"},
    {"title": "valid", "content": "body", "tags": ["ok", 123]},
    {"title": "valid", "content": "x" * 256_001},
])
def test_invalid_write_note_arguments_are_rejected_before_handler(monkeypatch, arguments):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", True)
    handler = AsyncMock()
    monkeypatch.setitem(mcp_router._TOOL_HANDLERS, "write_note", handler)

    response = asyncio.run(mcp_router.mcp_endpoint(_FakeRequest({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "write_note", "arguments": arguments},
    })))
    error = json.loads(response.body)["error"]

    assert error["code"] == -32602
    handler.assert_not_awaited()


def test_principal_override_argument_rejected_before_handler(monkeypatch):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", True)
    handler = AsyncMock()
    monkeypatch.setitem(mcp_router._TOOL_HANDLERS, "list_recent", handler)
    called = asyncio.run(mcp_router.mcp_endpoint(_FakeRequest({"jsonrpc": "2.0", "id": 2,
                  "method": "tools/call", "params": {"name": "list_recent", "arguments": {
                      "user_id": str(uuid4())}}})))
    assert json.loads(called.body)["error"]["code"] == -32602
    handler.assert_not_awaited()


# ── tokens must never be logged ──────────────────────────────────────────────

def test_no_logging_statement_in_mcp_router_references_the_token():
    src = inspect.getsource(mcp_router)
    for line in src.splitlines():
        if "logger." in line:
            assert "token" not in line.lower()


def test_mcp_api_key_service_has_no_logging_at_all():
    from services import mcp_api_key_service
    src = inspect.getsource(mcp_api_key_service)
    assert "logger" not in src
    assert "logging" not in src


@pytest.mark.parametrize("name", ["verify_pad", "snooze_review"])
def test_agent_cannot_attest_or_defer_even_with_write_scope(monkeypatch, name):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", False)
    monkeypatch.setattr(mcp_router, "async_session", _fake_async_session)
    principal = mcp_router.McpPrincipal(uuid4(), frozenset({"read", "write"}))
    monkeypatch.setattr(mcp_router, "verify_api_key_principal", AsyncMock(return_value=principal))
    request = _FakeRequest({
        "jsonrpc": "2.0", "id": 494, "method": "tools/call",
        "params": {"name": name, "arguments": {"pad_id": str(uuid4())}},
    }, headers={"authorization": "Bearer amk_x_y"})
    response = asyncio.run(mcp_router.mcp_endpoint(request))
    assert json.loads(response.body)["error"]["code"] == -32601


@pytest.mark.parametrize("variables", [{}, {"sujet": " "}, {"sujet": 42}, {"sujet": "x" * 1001}])
def test_template_validation_precedes_creation_and_is_journaled(monkeypatch, variables):
    monkeypatch.setattr(mcp_router, "PAD_DEV_MODE", True)
    journal, handler = AsyncMock(), AsyncMock()
    monkeypatch.setattr(mcp_router, "_journal_tool_call", journal)
    monkeypatch.setitem(mcp_router._TOOL_HANDLERS, "create_pad_from_template", handler)
    response = asyncio.run(mcp_router.mcp_endpoint(_FakeRequest({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "create_pad_from_template", "arguments": {
            "template_id": "compte-rendu", "variables": variables,
        }},
    })))
    error = json.loads(response.body)["error"]
    assert error["code"] == -32602 and error["data"]["status"] == 422
    handler.assert_not_awaited()
    journal.assert_awaited_once()
