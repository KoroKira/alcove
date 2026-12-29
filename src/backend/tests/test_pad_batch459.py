"""Batch pad operations (#459): replace/archive/rename/organize, N items.

Unit: item-count/size caps run before any write, MCP tool argument
validation. Integration (real PostgreSQL): mixed success with
per-pad snapshots, isolated conflict, zero-leak refusals (stranger /
non-owner archive / nonexistent pad all look identical), duplicate
pad_id, idempotent replay, and the API-token approval executor replay.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

import routers.mcp_router as mcp
from application.errors import ValidationError
from application.pad_batch import MAX_BATCH_ITEMS, batch_pads


def _ts(offset_seconds=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)).isoformat()


# ── Unit: caps run before any session/DB access ────────────────────────────

def test_batch_pads_rejects_empty_and_oversized_item_count():
    import asyncio

    with pytest.raises(ValidationError):
        asyncio.run(batch_pads(None, None, []))
    with pytest.raises(ValidationError):
        asyncio.run(batch_pads(None, None, "not-a-list"))
    too_many = [{"op": "archive", "pad_id": str(uuid4()),
                "expected_updated_at": _ts()} for _ in range(MAX_BATCH_ITEMS + 1)]
    with pytest.raises(ValidationError):
        asyncio.run(batch_pads(None, None, too_many))


def test_batch_pads_rejects_oversized_combined_content():
    import asyncio

    big = "x" * 4_500_000
    operations = [
        {"op": "replace", "pad_id": str(uuid4()),
         "expected_updated_at": _ts(), "content": big},
        {"op": "replace", "pad_id": str(uuid4()),
         "expected_updated_at": _ts(), "content": big},
    ]
    with pytest.raises(ValidationError):
        asyncio.run(batch_pads(None, None, operations))


# ── Unit: MCP tool wiring and argument validation ───────────────────────────

def test_batch_pads_tool_is_registered_write_tool():
    names = {tool["name"] for tool in mcp._TOOLS}
    assert "batch_pads" in names
    assert "batch_pads" in mcp._WRITE_TOOLS
    assert "batch_pads" in mcp._TOOL_HANDLERS
    tool = next(t for t in mcp._TOOLS if t["name"] == "batch_pads")
    assert {"operations", "confirm"} <= set(tool["inputSchema"]["required"])


@pytest.mark.parametrize("args,ok", [
    ({"operations": [{"op": "archive", "pad_id": str(uuid4()),
                      "expected_updated_at": "2026-01-01T00:00:00+00:00"}],
      "confirm": True}, True),
    # confirm missing
    ({"operations": [{"op": "archive", "pad_id": str(uuid4()),
                      "expected_updated_at": "2026-01-01T00:00:00+00:00"}]}, False),
    # replace requires content
    ({"operations": [{"op": "replace", "pad_id": str(uuid4()),
                      "expected_updated_at": "2026-01-01T00:00:00+00:00"}],
      "confirm": True}, False),
    # archive carries a field only replace/organize may use
    ({"operations": [{"op": "archive", "pad_id": str(uuid4()),
                      "expected_updated_at": "2026-01-01T00:00:00+00:00",
                      "folder": "x"}], "confirm": True}, False),
    # MCP never accepts a raw `data` object (content only)
    ({"operations": [{"op": "replace", "pad_id": str(uuid4()),
                      "expected_updated_at": "2026-01-01T00:00:00+00:00",
                      "data": {"content": "x"}}], "confirm": True}, False),
    # empty operations list
    ({"operations": [], "confirm": True}, False),
    # organize with no actual field to change
    ({"operations": [{"op": "organize", "pad_id": str(uuid4()),
                      "expected_updated_at": "2026-01-01T00:00:00+00:00"}],
      "confirm": True}, False),
])
def test_batch_pads_tool_argument_validation(args, ok):
    assert mcp._valid_tool_arguments("batch_pads", args) is ok


# ── Integration (real PostgreSQL) ───────────────────────────────────────────

async def _user(session, label):
    from database.models import UserStore
    uid = uuid4()
    session.add(UserStore(id=uid, username=f"{label}-{uid}",
                          email=f"{uid}@example.test"))
    await session.flush()
    return uid


async def _pad(session, owner, name, content="x\n", pad_type="document"):
    from application.membership import MembershipService
    from database.models import PadStore
    data = {"content": content, "format": "markdown"} if pad_type == "document" \
        else {"columns": [], "rows": [], "groupBy": None}
    pad = PadStore(id=uuid4(), owner_id=owner, display_name=name, data=data,
                   pad_type=pad_type, sharing_policy="private", whitelist=[])
    session.add(pad)
    await session.flush()
    await MembershipService(session).ensure_owner(pad.id, owner)
    await session.commit()
    await session.refresh(pad)
    return pad


@pytest.mark.integration
async def test_batch_mixed_success_snapshots_each_pad(integration_session):
    from application.principal import Principal
    from sqlalchemy import select
    from database.models.version_model import PadVersion

    owner = await _user(integration_session, "o")
    replace_pad = await _pad(integration_session, owner, "R")
    archive_pad_ = await _pad(integration_session, owner, "A")
    rename_pad = await _pad(integration_session, owner, "N")
    principal = Principal(id=owner, auth_type="api_token",
                          scopes=frozenset({"pads:write"}))

    result = await batch_pads(integration_session, principal, [
        {"op": "replace", "pad_id": str(replace_pad.id),
         "expected_updated_at": replace_pad.updated_at.isoformat(),
         "content": "nouveau\n"},
        {"op": "archive", "pad_id": str(archive_pad_.id),
         "expected_updated_at": archive_pad_.updated_at.isoformat()},
        {"op": "rename", "pad_id": str(rename_pad.id),
         "expected_updated_at": rename_pad.updated_at.isoformat(),
         "display_name": "Renommé"},
    ], source="api")

    assert result["summary"] == {"total": 3, "succeeded": 3, "conflicts": 0, "refused": 0}
    for item in result["results"]:
        assert item["status"] == "success"

    versions = (await integration_session.execute(
        select(PadVersion.pad_id, PadVersion.snapshot_reason))).all()
    by_pad = {row.pad_id: row.snapshot_reason for row in versions}
    assert by_pad[replace_pad.id] == "api_batch_replace"
    assert by_pad[archive_pad_.id] == "archive_pad"
    assert rename_pad.id not in by_pad  # metadata-only write, no snapshot


@pytest.mark.integration
async def test_batch_conflict_is_isolated_no_orphan_snapshot(integration_session):
    from application.principal import Principal
    from sqlalchemy import select
    from database.models.version_model import PadVersion

    owner = await _user(integration_session, "o")
    stale_pad = await _pad(integration_session, owner, "Stale")
    ok_pad = await _pad(integration_session, owner, "OK")
    principal = Principal(id=owner, auth_type="api_token",
                          scopes=frozenset({"pads:write"}))
    stale_expected = stale_pad.updated_at
    stale_id, ok_id = str(stale_pad.id), str(ok_pad.id)

    # Move the first pad on so its expected_updated_at is now wrong.
    await batch_pads(integration_session, principal, [
        {"op": "rename", "pad_id": str(stale_pad.id),
         "expected_updated_at": stale_pad.updated_at.isoformat(),
         "display_name": "Touched"},
    ])

    result = await batch_pads(integration_session, principal, [
        {"op": "replace", "pad_id": str(stale_pad.id),
         "expected_updated_at": stale_expected.isoformat(), "content": "perdu\n"},
        {"op": "rename", "pad_id": str(ok_pad.id),
         "expected_updated_at": ok_pad.updated_at.isoformat(),
         "display_name": "Second"},
    ])
    # Capture ids before asserting: the conflicted item rolls back,
    # which expires ORM attributes on the shared test session.
    by_pad_id = {r["pad_id"]: r for r in result["results"]}
    assert by_pad_id[stale_id]["status"] == "conflict"
    assert by_pad_id[ok_id]["status"] == "success"
    assert result["summary"]["conflicts"] == 1 and result["summary"]["succeeded"] == 1

    rows = (await integration_session.execute(
        select(PadVersion).where(PadVersion.pad_id == stale_id))).scalars().all()
    assert rows == []  # the lost replace never snapshotted anything


@pytest.mark.integration
async def test_batch_stranger_and_missing_pad_indistinguishable(integration_session):
    from application.principal import Principal

    owner = await _user(integration_session, "o")
    stranger = await _user(integration_session, "s")
    pad = await _pad(integration_session, owner, "Private")
    principal = Principal(id=stranger, auth_type="api_token",
                          scopes=frozenset({"pads:write"}))

    result = await batch_pads(integration_session, principal, [
        {"op": "archive", "pad_id": str(pad.id),
         "expected_updated_at": pad.updated_at.isoformat()},
        {"op": "archive", "pad_id": str(uuid4()),
         "expected_updated_at": datetime.now(timezone.utc).isoformat()},
    ])
    foreign, missing = result["results"]
    assert foreign["status"] == missing["status"] == "refused"
    assert foreign["code"] == missing["code"] == "not_found_or_denied"
    assert foreign["message"] == missing["message"]


@pytest.mark.integration
async def test_batch_editor_cannot_archive_generic_refusal(integration_session):
    from application.principal import Principal
    from database.models import PadMemberStore

    owner = await _user(integration_session, "o")
    editor = await _user(integration_session, "e")
    pad = await _pad(integration_session, owner, "Shared")
    integration_session.add(
        PadMemberStore(pad_id=pad.id, user_id=editor, role="editor"))
    await integration_session.commit()

    principal = Principal(id=editor, auth_type="api_token",
                          scopes=frozenset({"pads:write"}))
    result = await batch_pads(integration_session, principal, [
        {"op": "archive", "pad_id": str(pad.id),
         "expected_updated_at": pad.updated_at.isoformat()},
    ])
    item = result["results"][0]
    assert item["status"] == "refused" and item["code"] == "not_found_or_denied"
    assert "owner" not in item["message"].lower()


@pytest.mark.integration
async def test_batch_duplicate_pad_id_second_occurrence_refused(integration_session):
    from application.principal import Principal

    owner = await _user(integration_session, "o")
    pad = await _pad(integration_session, owner, "Dup")
    principal = Principal(id=owner, auth_type="api_token",
                          scopes=frozenset({"pads:write"}))

    result = await batch_pads(integration_session, principal, [
        {"op": "rename", "pad_id": str(pad.id),
         "expected_updated_at": pad.updated_at.isoformat(), "display_name": "First"},
        {"op": "rename", "pad_id": str(pad.id),
         "expected_updated_at": pad.updated_at.isoformat(), "display_name": "Second"},
    ])
    first, second = result["results"]
    assert first["status"] == "success"
    assert second["status"] == "refused" and second["code"] == "duplicate_pad"


@pytest.mark.integration
async def test_batch_idempotent_replay_no_second_snapshot(integration_session):
    from application.principal import Principal
    from sqlalchemy import select
    from database.models.version_model import PadVersion

    owner = await _user(integration_session, "o")
    pad = await _pad(integration_session, owner, "Idem")
    principal = Principal(id=owner, auth_type="api_token",
                          scopes=frozenset({"pads:write"}))
    operations = [{"op": "replace", "pad_id": str(pad.id),
                   "expected_updated_at": pad.updated_at.isoformat(),
                   "content": "once\n"}]

    first = await batch_pads(integration_session, principal, operations,
                             idempotency_key="batch-key-1")
    assert first["results"][0]["status"] == "success"
    assert first["results"][0]["replayed"] is False

    second = await batch_pads(integration_session, principal, operations,
                              idempotency_key="batch-key-1")
    assert second["results"][0]["replayed"] is True

    rows = (await integration_session.execute(
        select(PadVersion).where(PadVersion.pad_id == pad.id))).scalars().all()
    assert len(rows) == 1


@pytest.mark.integration
async def test_batch_over_limit_refuses_before_any_write(integration_session):
    from application.principal import Principal
    from sqlalchemy import select
    from database.models.version_model import PadVersion

    owner = await _user(integration_session, "o")
    pad = await _pad(integration_session, owner, "Guard")
    principal = Principal(id=owner, auth_type="api_token",
                          scopes=frozenset({"pads:write"}))
    operations = [{"op": "rename", "pad_id": str(pad.id),
                   "expected_updated_at": pad.updated_at.isoformat(),
                   "display_name": f"n{i}"} for i in range(MAX_BATCH_ITEMS + 1)]

    with pytest.raises(ValidationError):
        await batch_pads(integration_session, principal, operations)
    rows = (await integration_session.execute(
        select(PadVersion).where(PadVersion.pad_id == pad.id))).scalars().all()
    assert rows == []


@pytest.mark.integration
async def test_batch_pads_api_proposal_executor_replays(integration_session):
    """The approval executor replays a batch_pads API-token proposal
    through the exact same application.pad_batch.batch_pads call."""
    from routers.agent_approvals_router import _executor

    owner = await _user(integration_session, "o")
    pad = await _pad(integration_session, owner, "Approved")
    row = SimpleNamespace(
        source="api_token", owner_id=owner, scopes=["pads:write"],
        # credential_id None: audit FK has no fake token row to point at.
        credential_id=None, workspace_id=None, credential_name="Token",
        operation="batch_pads",
        arguments={
            "operations": [{"op": "archive", "pad_id": str(pad.id),
                           "expected_updated_at": pad.updated_at.isoformat()}],
            "reason": None, "idempotency_key": None,
        },
    )
    result = await _executor(integration_session, row)
    assert result["summary"]["succeeded"] == 1
    assert result["results"][0]["status"] == "success"


@pytest.mark.integration
async def test_batch_failed_item_rolls_back_its_idempotency_reservation(
        integration_session):
    """A conflicted item must not leave an orphan reservation that the
    next item's commit persists: retrying the same batch with the same
    key conflicts again on item 0 (not "in progress") and replays item 1.
    """
    from application.principal import Principal

    owner = await _user(integration_session, "o")
    stale_pad = await _pad(integration_session, owner, "Stale")
    ok_pad = await _pad(integration_session, owner, "OK")
    principal = Principal(id=owner, auth_type="api_token",
                          scopes=frozenset({"pads:write"}))
    stale_expected = stale_pad.updated_at
    await batch_pads(integration_session, principal, [
        {"op": "rename", "pad_id": str(stale_pad.id),
         "expected_updated_at": stale_pad.updated_at.isoformat(),
         "display_name": "Touched"},
    ])
    operations = [
        {"op": "rename", "pad_id": str(stale_pad.id),
         "expected_updated_at": stale_expected.isoformat(),
         "display_name": "Perdu"},
        {"op": "rename", "pad_id": str(ok_pad.id),
         "expected_updated_at": ok_pad.updated_at.isoformat(),
         "display_name": "Second"},
    ]
    first = await batch_pads(integration_session, principal, operations,
                             idempotency_key="batch-rollback-proof")
    assert [r["status"] for r in first["results"]] == ["conflict", "success"]
    retry = await batch_pads(integration_session, principal, operations,
                             idempotency_key="batch-rollback-proof")
    assert [r["status"] for r in retry["results"]] == ["conflict", "success"]
    assert retry["results"][1]["replayed"] is True
