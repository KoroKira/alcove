"""API/MCP folder rename/delete (#461): no hierarchy, so rename is the
only "move". Thin wrapper over application.trash_folders adding
idempotency and workspace-binding refusal for external credentials.

Unit: MCP tool wiring and argument validation. Integration (real
PostgreSQL): rename/delete migrate pads, grants and links exactly like
the existing owner-session endpoint; a workspace-bound credential and
a nonexistent folder are indistinguishable; idempotent replay; the
approval executor replays both operations.
"""

import hashlib
from uuid import uuid4

import pytest

import routers.mcp_router as mcp
from application.errors import ConflictError, ResourceNotFoundError
from application.folder_ops import delete_folder, rename_folder


# ── Unit: MCP tool wiring and argument validation ───────────────────────────

def test_folder_tools_are_registered_write_tools():
    names = {tool["name"] for tool in mcp._TOOLS}
    assert {"rename_folder", "delete_folder"} <= names
    assert {"rename_folder", "delete_folder"} <= mcp._WRITE_TOOLS
    assert {"rename_folder", "delete_folder"} <= set(mcp._TOOL_HANDLERS)
    for name in ("rename_folder", "delete_folder"):
        tool = next(t for t in mcp._TOOLS if t["name"] == name)
        assert "confirm" in tool["inputSchema"]["required"]


@pytest.mark.parametrize("name,args,ok", [
    ("rename_folder", {"folder": "A", "new_name": "B", "confirm": True}, True),
    ("rename_folder", {"folder": "A", "new_name": "B"}, False),
    ("rename_folder", {"folder": "A", "confirm": True}, False),
    ("rename_folder", {"folder": "", "new_name": "B", "confirm": True}, False),
    ("delete_folder", {"folder": "A", "confirm": True}, True),
    ("delete_folder", {"folder": "A"}, False),
    ("delete_folder", {"folder": "A", "confirm": "true"}, False),
    ("delete_folder", {"folder": "A", "confirm": True,
                       "reason": "x" * 501}, False),
])
def test_folder_tool_argument_validation(name, args, ok):
    assert mcp._valid_tool_arguments(name, args) is ok


# ── Integration (real PostgreSQL) ───────────────────────────────────────────

async def _seed(session):
    from database.models import PadStore, UserStore

    ids = {name: uuid4() for name in ("owner", "admin")}
    session.add_all([
        UserStore(id=user_id, username=f"fo-{name}-{user_id}",
                  email=f"fo-{name}-{user_id}@example.test",
                  folders=["Maker", "Vide"] if name == "owner" else [])
        for name, user_id in ids.items()
    ])

    def pad(name, folder="Maker"):
        return PadStore(id=uuid4(), owner_id=ids["owner"], display_name=name,
                        data={"content": name, "format": "markdown"},
                        sharing_policy="private", whitelist=[],
                        pad_type="document", folder=folder)

    pads = {"active": pad("active"), "sibling": pad("sibling", folder="Autre")}
    session.add_all(list(pads.values()))
    await session.commit()
    for p in pads.values():
        await session.refresh(p)
    return ids, pads


@pytest.mark.integration
async def test_rename_folder_migrates_pads_grants_links_updated_at_unchanged(
        integration_session):
    from application.principal import Principal
    from database.models import PadStore, UserStore
    from database.models.sharing_model import FolderMemberStore, ShareLinkStore
    from sqlalchemy import select

    ids, pads = await _seed(integration_session)
    before_updated_at = pads["active"].updated_at
    integration_session.add_all([
        FolderMemberStore(owner_id=ids["owner"], folder="Maker",
                          user_id=ids["admin"], role="editor"),
        ShareLinkStore(owner_id=ids["owner"], folder="Maker",
                       token_hash=hashlib.sha256(uuid4().bytes).hexdigest(),
                       role="viewer"),
    ])
    await integration_session.commit()

    principal = Principal(id=ids["owner"], auth_type="api_token",
                          scopes=frozenset({"pads:write"}))
    response, replayed = await rename_folder(
        integration_session, principal, "Maker", "Atelier")
    assert replayed is False
    assert response["renamed"] is True and response["pads_moved"] == 1

    row = (await integration_session.execute(
        select(PadStore.folder, PadStore.updated_at).where(
            PadStore.id == pads["active"].id))).one()
    assert row.folder == "Atelier"
    assert row.updated_at == before_updated_at  # rename never bumps pad updated_at
    member = (await integration_session.execute(
        select(FolderMemberStore).where(
            FolderMemberStore.owner_id == ids["owner"],
            FolderMemberStore.folder == "Atelier"))).scalar_one()
    assert member.folder == "Atelier"
    user = await UserStore.get_by_id(integration_session, ids["owner"])
    assert list(user.folders) == ["Atelier", "Vide"]


@pytest.mark.integration
async def test_rename_folder_conflict_with_existing_name(integration_session):
    from application.principal import Principal

    ids, _pads = await _seed(integration_session)
    principal = Principal(id=ids["owner"], auth_type="api_token",
                          scopes=frozenset({"pads:write"}))
    with pytest.raises(ConflictError):
        await rename_folder(integration_session, principal, "Maker", "vide")


@pytest.mark.integration
async def test_delete_folder_moves_pads_to_root_revokes_folder_sharing_only(
        integration_session):
    from application.principal import Principal
    from database.models import PadStore
    from database.models.pad_member_model import PadMemberStore
    from database.models.sharing_model import FolderMemberStore, ShareLinkStore
    from sqlalchemy import select

    ids, pads = await _seed(integration_session)
    integration_session.add_all([
        FolderMemberStore(owner_id=ids["owner"], folder="Maker",
                          user_id=ids["admin"], role="editor"),
        ShareLinkStore(owner_id=ids["owner"], folder="Maker",
                       token_hash=hashlib.sha256(uuid4().bytes).hexdigest(),
                       role="viewer"),
        PadMemberStore(pad_id=pads["active"].id, user_id=ids["admin"],
                      role="viewer"),
    ])
    await integration_session.commit()

    principal = Principal(id=ids["owner"], auth_type="api_token",
                          scopes=frozenset({"pads:write"}))
    response, _replayed = await delete_folder(integration_session, principal, "Maker")
    assert response["pads_moved_to_root"] == 1
    assert response["folder_members_revoked"] == 1
    assert response["share_links_revoked"] == 1

    folder = (await integration_session.execute(
        select(PadStore.folder).where(PadStore.id == pads["active"].id)
    )).scalar_one()
    assert folder is None
    direct_grant = (await integration_session.execute(
        select(PadMemberStore).where(PadMemberStore.pad_id == pads["active"].id)
    )).scalars().all()
    assert len(direct_grant) == 1  # direct per-pad grant survives


@pytest.mark.integration
async def test_nonexistent_folder_and_workspace_bound_token_indistinguishable(
        integration_session):
    from application.principal import Principal

    ids, _pads = await _seed(integration_session)
    unbound = Principal(id=ids["owner"], auth_type="api_token",
                        scopes=frozenset({"pads:write"}))
    bound = Principal(id=ids["owner"], auth_type="api_token",
                      scopes=frozenset({"pads:write"}), workspace_id=uuid4())

    with pytest.raises(ResourceNotFoundError) as missing:
        await rename_folder(integration_session, unbound, "Nope", "Nouveau")
    with pytest.raises(ResourceNotFoundError) as scoped:
        await rename_folder(integration_session, bound, "Maker", "Nouveau")
    assert str(missing.value) == str(scoped.value)


@pytest.mark.integration
async def test_rename_folder_idempotent_replay(integration_session):
    from application.principal import Principal

    ids, _pads = await _seed(integration_session)
    principal = Principal(id=ids["owner"], auth_type="api_token",
                          scopes=frozenset({"pads:write"}))
    first, replayed_1 = await rename_folder(
        integration_session, principal, "Maker", "Atelier",
        idempotency_key="folder-key-1")
    assert replayed_1 is False
    second, replayed_2 = await rename_folder(
        integration_session, principal, "Maker", "Atelier",
        idempotency_key="folder-key-1")
    assert replayed_2 is True
    assert first == second

    with pytest.raises(ConflictError):
        await rename_folder(integration_session, principal, "Atelier", "Autre",
                            idempotency_key="folder-key-1")


@pytest.mark.integration
async def test_delete_folder_idempotent_replay(integration_session):
    from application.principal import Principal

    ids, _pads = await _seed(integration_session)
    principal = Principal(id=ids["owner"], auth_type="api_token",
                          scopes=frozenset({"pads:write"}))
    first, replayed_1 = await delete_folder(
        integration_session, principal, "Vide", idempotency_key="del-key-1")
    assert replayed_1 is False
    second, replayed_2 = await delete_folder(
        integration_session, principal, "Vide", idempotency_key="del-key-1")
    assert replayed_2 is True
    assert first == second


@pytest.mark.integration
async def test_folder_ops_approval_executor_replays(integration_session):
    from types import SimpleNamespace

    from routers.agent_approvals_router import _executor

    ids, _pads = await _seed(integration_session)
    rename_row = SimpleNamespace(
        source="api_token", owner_id=ids["owner"], scopes=["pads:write"],
        credential_id=None, workspace_id=None, credential_name="Token",
        operation="rename_folder",
        arguments={"folder": "Maker", "new_name": "Atelier",
                  "reason": None, "idempotency_key": None},
    )
    result = await _executor(integration_session, rename_row)
    assert result["renamed"] is True and result["folder"] == "Atelier"

    delete_row = SimpleNamespace(
        source="api_token", owner_id=ids["owner"], scopes=["pads:write"],
        credential_id=None, workspace_id=None, credential_name="Token",
        operation="delete_folder",
        arguments={"folder": "Vide", "reason": None, "idempotency_key": None},
    )
    result = await _executor(integration_session, delete_row)
    assert result["folder"] == "Vide"
