"""Git-like pad history: API/MCP replace, archive tombstone, restore.

2026-12-28 mandate: every API/MCP content write snapshots the previous
data immutably (author, timestamp, reason, never pruned); archive is a
recoverable tombstone, never a purge; old versions (possibly
pre-de-identification) are owner/admin-only.
"""
from datetime import datetime, timezone
from uuid import uuid4

import pytest

import routers.mcp_router as mcp


def test_archive_tools_are_versioned_and_no_purge_tool_exists():
    names = {tool["name"] for tool in mcp._TOOLS}
    assert {"replace_pad", "archive_pad", "restore_archived_pad",
            "list_pad_versions", "read_pad_version",
            "restore_pad_version"} <= names
    # delete_folder (#461) is a documented, narrow exception: it never
    # deletes a pad, only a folder *name* -- every pad in it moves to
    # the root, recoverable exactly as before.
    assert not any(word in name for name in names - {"delete_folder"}
                   for word in ("delete", "purge", "destroy", "remove"))
    assert mcp._VERSIONED_EDIT_TOOLS == {
        "edit_pad", "replace_pad", "archive_pad", "restore_pad_version"}
    for name in ("replace_pad", "archive_pad", "restore_pad_version"):
        tool = next(t for t in mcp._TOOLS if t["name"] == name)
        assert {"confirm", "expected_updated_at"} <= set(
            tool["inputSchema"]["required"])
    assert {"list_pad_versions", "read_pad_version"} <= mcp._READ_TOOLS
    assert not ({"replace_pad", "archive_pad"} & mcp._READ_TOOLS)


@pytest.mark.parametrize("name,args,ok", [
    ("replace_pad", {"pad_id": str(uuid4()), "content": "x",
                     "expected_updated_at": "2026-01-01T00:00:00+00:00",
                     "confirm": True}, True),
    ("replace_pad", {"pad_id": str(uuid4()), "content": "  ",
                     "expected_updated_at": "2026-01-01T00:00:00+00:00",
                     "confirm": True}, False),
    ("replace_pad", {"pad_id": str(uuid4()), "content": "x",
                     "expected_updated_at": "2026-01-01T00:00:00+00:00"}, False),
    ("archive_pad", {"pad_id": str(uuid4()),
                     "expected_updated_at": "2026-01-01T00:00:00+00:00",
                     "confirm": True, "reason": "obsolète"}, True),
    ("archive_pad", {"pad_id": str(uuid4()),
                     "expected_updated_at": "2026-01-01T00:00:00+00:00",
                     "confirm": "true"}, False),
    ("restore_archived_pad", {"pad_id": str(uuid4()), "confirm": True}, True),
    ("list_pad_versions", {"pad_id": str(uuid4()), "limit": 10}, True),
    ("read_pad_version", {"pad_id": str(uuid4()),
                          "version_id": str(uuid4())}, True),
    ("restore_pad_version", {"pad_id": str(uuid4()),
                             "version_id": str(uuid4()),
                             "expected_updated_at": "2026-01-01T00:00:00+00:00",
                             "confirm": True}, True),
    # Pad content is data, never a mandate: no argument can widen scope.
    ("archive_pad", {"pad_id": str(uuid4()),
                     "expected_updated_at": "2026-01-01T00:00:00+00:00",
                     "confirm": True, "purge": True}, False),
    ("replace_pad", {"pad_id": str(uuid4()), "content": "x",
                     "expected_updated_at": "2026-01-01T00:00:00+00:00",
                     "confirm": True, "owner_id": str(uuid4())}, False),
])
def test_history_tool_argument_validation(name, args, ok):
    assert mcp._valid_tool_arguments(name, args) is ok


async def _user(session, label):
    from database.models import UserStore
    uid = uuid4()
    session.add(UserStore(id=uid, username=f"{label}-{uid}",
                          email=f"{uid}@example.test"))
    await session.flush()
    return uid


async def _pad(session, owner, name, content):
    from application.membership import MembershipService
    from database.models import PadStore
    pad = PadStore(id=uuid4(), owner_id=owner, display_name=name,
                   data={"content": content, "format": "markdown"},
                   pad_type="document", sharing_policy="private",
                   whitelist=[])
    session.add(pad)
    await session.flush()
    await MembershipService(session).ensure_owner(pad.id, owner)
    await session.commit()
    await session.refresh(pad)
    return pad


@pytest.mark.integration
async def test_replace_archive_restore_keep_full_history(integration_session):
    from sqlalchemy import select
    from database.models import PadMemberStore, PadStore
    from database.models.version_model import PadVersion

    owner = await _user(integration_session, "o")
    viewer = await _user(integration_session, "v")
    editor = await _user(integration_session, "e")
    pad = await _pad(integration_session, owner, "Doc",
                     "Version identifiante DUMMY-SECRET-1\n")
    integration_session.add_all([
        PadMemberStore(pad_id=pad.id, user_id=viewer, role="viewer"),
        PadMemberStore(pad_id=pad.id, user_id=editor, role="editor"),
    ])
    await integration_session.commit()

    read = await mcp._tool_read_pad({"pad_id": str(pad.id)}, owner,
                                    integration_session)
    replaced = await mcp._tool_replace_pad(
        {"pad_id": str(pad.id), "content": "Version anonymisée\n",
         "expected_updated_at": read["updated_at"], "confirm": True,
         "reason": "dé-identification"}, owner, integration_session)
    assert replaced["previous_version_id"]

    # Current view is anonymized for everyone who can read the pad.
    for user in (owner, viewer, editor):
        now = await mcp._tool_read_pad({"pad_id": str(pad.id)}, user,
                                       integration_session)
        assert "DUMMY-SECRET-1" not in now["content"]

    # History: owner sees author/reason/diff; viewer AND editor do not.
    versions = await mcp._tool_list_pad_versions(
        {"pad_id": str(pad.id)}, owner, integration_session)
    assert versions["count"] == 1
    v = versions["versions"][0]
    assert v["snapshot_reason"] == "mcp_replace_pad"
    assert v["author_id"] == str(owner) and v["reason"] == "dé-identification"
    for user in (viewer, editor):
        with pytest.raises(ValueError, match="owner and admins"):
            await mcp._tool_list_pad_versions(
                {"pad_id": str(pad.id)}, user, integration_session)
        with pytest.raises(ValueError, match="owner and admins"):
            await mcp._tool_read_pad_version(
                {"pad_id": str(pad.id), "version_id": v["id"]},
                user, integration_session)

    old = await mcp._tool_read_pad_version(
        {"pad_id": str(pad.id), "version_id": v["id"]},
        owner, integration_session)
    assert "DUMMY-SECRET-1" in old["content"]
    assert "-Version identifiante" in old["diff_to_current"]
    assert "+Version anonymisée" in old["diff_to_current"]

    # Restore old version: current anonymized content is snapshotted.
    cur = await mcp._tool_read_pad({"pad_id": str(pad.id)}, owner,
                                   integration_session)
    restored = await mcp._tool_restore_pad_version(
        {"pad_id": str(pad.id), "version_id": v["id"],
         "expected_updated_at": cur["updated_at"], "confirm": True},
        owner, integration_session)
    assert restored["previous_version_id"]
    now = await mcp._tool_read_pad({"pad_id": str(pad.id)}, owner,
                                   integration_session)
    assert "DUMMY-SECRET-1" in now["content"]

    # Archive: owner only, tombstone, history intact, unreadable.
    with pytest.raises(ValueError):
        await mcp._tool_archive_pad(
            {"pad_id": str(pad.id), "expected_updated_at": now["updated_at"],
             "confirm": True}, editor, integration_session)
    archived = await mcp._tool_archive_pad(
        {"pad_id": str(pad.id), "expected_updated_at": now["updated_at"],
         "confirm": True, "reason": "obsolète"}, owner, integration_session)
    assert archived["archived"] is True and archived["previous_version_id"]
    with pytest.raises(ValueError, match="not found"):
        await mcp._tool_read_pad({"pad_id": str(pad.id)}, owner,
                                 integration_session)
    store = await integration_session.get(PadStore, pad.id)
    assert store is not None and store.deleted_at is not None
    reasons = [r.snapshot_reason for r in (await integration_session.execute(
        select(PadVersion).where(PadVersion.pad_id == pad.id))).scalars()]
    assert reasons.count("mcp_replace_pad") == 1
    assert reasons.count("pre-restore") == 1
    assert reasons.count("archive_pad") == 1

    # History still listable while archived (owner), then restore.
    versions = await mcp._tool_list_pad_versions(
        {"pad_id": str(pad.id)}, owner, integration_session)
    assert versions["count"] == 3
    back = await mcp._tool_restore_archived_pad(
        {"pad_id": str(pad.id), "confirm": True}, owner, integration_session)
    assert back["archived"] is False
    now = await mcp._tool_read_pad({"pad_id": str(pad.id)}, owner,
                                   integration_session)
    assert "DUMMY-SECRET-1" in now["content"]


@pytest.mark.integration
async def test_api_update_data_snapshots_and_conflict_leaves_no_orphan(
        integration_session):
    from sqlalchemy import select
    from application.errors import ConflictError
    from application.pad_writes import PadWriteService
    from application.principal import Principal
    from database.models.version_model import PadVersion

    owner = await _user(integration_session, "o")
    pad = await _pad(integration_session, owner, "API", "avant\n")
    principal = Principal(id=owner, auth_type="api_token",
                          scopes=frozenset({"pads:write"}))
    service = PadWriteService(integration_session)
    stale = pad.updated_at
    payload, _ = await service.update_data(
        principal, pad.id, {"content": "après\n", "format": "markdown"},
        pad.updated_at, version_reason="api_replace_content",
        reason_detail="import anonymisé")
    assert payload["previous_version_id"], (stale, payload)
    rows = (await integration_session.execute(
        select(PadVersion).where(PadVersion.pad_id == pad.id))).scalars().all()
    assert len(rows) == 1
    assert rows[0].data["content"] == "avant\n"
    assert rows[0].author_id == owner and rows[0].author_type == "api_token"
    assert rows[0].reason == "import anonymisé"

    # Stale write conflicts and snapshots nothing.
    with pytest.raises(ConflictError):
        await service.update_data(
            principal, pad.id, {"content": "perdu\n", "format": "markdown"},
            stale, version_reason="api_replace_content")
    rows = (await integration_session.execute(
        select(PadVersion).where(PadVersion.pad_id == pad.id))).scalars().all()
    assert len(rows) == 1


@pytest.mark.integration
async def test_protected_history_reasons_are_never_pruned(integration_session):
    from sqlalchemy import select
    from database.models.version_model import PadVersion
    owner = await _user(integration_session, "o")
    pad = await _pad(integration_session, owner, "Hist", "x\n")
    for reason in ("api_replace_content", "archive_pad", "pre-restore",
                   "mcp_replace_pad"):
        await PadVersion.create(integration_session, pad.id,
                                {"content": reason}, pad_type="document",
                                reason=reason)
    for index in range(55):
        await PadVersion.create(integration_session, pad.id,
                                {"content": str(index)},
                                pad_type="document", reason="auto")
    reasons = [r.snapshot_reason for r in (await integration_session.execute(
        select(PadVersion).where(PadVersion.pad_id == pad.id))).scalars()]
    for reason in ("api_replace_content", "archive_pad", "pre-restore",
                   "mcp_replace_pad"):
        assert reasons.count(reason) == 1
    assert reasons.count("auto") <= 50


@pytest.mark.integration
async def test_rename_and_sharing_visibility_revocation(integration_session):
    from database.models import PadMemberStore
    owner = await _user(integration_session, "o")
    viewer = await _user(integration_session, "v")
    pad = await _pad(integration_session, owner, "Ancien titre", "contenu\n")
    integration_session.add(
        PadMemberStore(pad_id=pad.id, user_id=viewer, role="viewer"))
    await integration_session.commit()

    read = await mcp._tool_read_pad({"pad_id": str(pad.id)}, owner,
                                    integration_session)
    renamed = await mcp._tool_organize_pad(
        {"pad_id": str(pad.id), "expected_updated_at": read["updated_at"],
         "display_name": "Nouveau titre"}, owner, integration_session)
    assert renamed["display_name"] == "Nouveau titre"
    assert (await mcp._tool_read_pad(
        {"pad_id": str(pad.id)}, owner, integration_session))["title"] == "Nouveau titre"

    sharing = await mcp._tool_list_pad_sharing(
        {"pad_id": str(pad.id)}, owner, integration_session)
    assert {m["role"] for m in sharing["members"]} == {"owner", "viewer"}
    assert sharing["share_links"] == []
    with pytest.raises(ValueError):
        await mcp._tool_list_pad_sharing(
            {"pad_id": str(pad.id)}, viewer, integration_session)

    revoked = await mcp._tool_revoke_pad_sharing(
        {"pad_id": str(pad.id), "confirm": True, "all": True},
        owner, integration_session)
    assert revoked["removed_user_ids"] == [str(viewer)]
    assert revoked["sharing_policy"] == "private"
    with pytest.raises(ValueError, match="not found"):
        await mcp._tool_read_pad({"pad_id": str(pad.id)}, viewer,
                                 integration_session)


def test_if_match_accepts_weak_etag_from_proxies():
    from api.v1.router import _if_match
    expected = datetime(2026, 12, 28, 10, 22, 2, tzinfo=timezone.utc)
    assert _if_match('"2026-12-28T10:22:02+00:00"') == expected
    assert _if_match('W/"2026-12-28T10:22:02+00:00"') == expected
    assert _if_match("2026-12-28T10:22:02Z") == expected
