import io
from datetime import datetime, timezone
from uuid import uuid4

import pytest

import application.exact_search as exact
import routers.mcp_router as mcp
from application.errors import ValidationError
from database.models import PadMemberStore
from test_pad_history_archive import _pad, _user


def test_strings_and_non_overlapping_literal():
    assert list(exact._strings({"aa": [42, {"key": "aaa"}, None]})) == ["aa", "key", "aaa"]
    for sensitive, count in [(True, 1), (False, 2)]:
        rx = exact._compile("aa", "literal", sensitive)
        assert exact._counts(io.BytesIO(b'[]\n["aaaAA",""]\n'), rx, False) == [(count, 0)]


@pytest.mark.parametrize("pattern", [r"(a+)+$", "(a*)*", "(.*)+", r"(x)\1", "(?=x)", "a"*201])
def test_regex_refusal(pattern):
    with pytest.raises(ValidationError):
        exact._compile(pattern, "regex", True)


def test_mcp_validation():
    name = "count_exact_occurrences"
    assert name in mcp._READ_TOOLS
    assert mcp._valid_tool_arguments(name, {"query": "abc"})
    for bad in ({"case_sensitive": 1}, {"workspace_id": "bad"}, {"history": True}):
        assert not mcp._valid_tool_arguments(name, {"query": "abc", **bad})


@pytest.mark.integration
async def test_exact_scope_and_anonymisation(integration_session, monkeypatch):
    s = integration_session
    owner, viewer = await _user(s, "owner"), await _user(s, "viewer")
    folder = str(uuid4())
    shared = await _pad(s, owner, "shared", "DUMMY7 DUMMY7")
    hidden = await _pad(s, owner, "private", "DUMMY7")
    own = await _pad(s, viewer, "DUMMY8", "DUMMY8")
    trash = await _pad(s, viewer, "trash", "DUMMY7")
    for pad in (shared, hidden, own, trash):
        pad.folder = folder
    trash.deleted_at = datetime.now(timezone.utc)
    s.add(PadMemberStore(pad_id=shared.id, user_id=viewer, role="viewer"))
    await s.commit()
    result = await exact.count_exact_occurrences(s, viewer, folder=folder, query=r"DUMMY\d", mode="regex")
    assert result["pads_scanned"] == 2 and result["total_occurrences"] == 4
    assert [r["display_name"] for r in result["results"]] == ["shared", "DUMMY8"]
    read = await mcp._tool_read_pad({"pad_id": str(shared.id)}, owner, s)
    replaced = await mcp._tool_replace_pad(
        {"pad_id": str(shared.id), "content": "anonymous", "confirm": True,
         "expected_updated_at": read["updated_at"]}, owner, s)
    assert replaced["previous_version_id"]
    result = await exact.count_exact_occurrences(s, viewer, folder=folder, query="DUMMY7", include_zero=True)
    assert result["pads_scanned"] == len(result["results"]) == 2
    assert result["total_occurrences"] == 0
    monkeypatch.setattr(exact, "MAX_PADS", 1)
    with pytest.raises(ValidationError, match="maximum 1"):
        await exact.count_exact_occurrences(s, viewer, folder=folder, query="x")


def test_isolated_regex_worker(tmp_path):
    with (tmp_path / "input").open("w+b") as stream:
        stream.write(b'["a+", 0]\n["aaa aaa", "a"]\n')
        assert exact._counts(stream, exact._compile("a+", "regex", True), True) == [(2, 1)]


async def test_exact_post_charges_only_read_budget(monkeypatch):
    from starlette.requests import Request
    from api.v1.router import ApiTokenService, require_v1_auth
    from application.principal import Principal

    async def authenticate(self, credentials, **charges):
        assert charges["writes"] == charges["pads"] == 0
        return Principal(id=uuid4())

    monkeypatch.setattr(ApiTokenService, "authenticate", authenticate)
    request = Request({"type": "http", "method": "POST", "path": "/api/v1/search/exact",
                       "headers": [(b"authorization", b"Bearer dummy")]})
    await require_v1_auth(request, None)
