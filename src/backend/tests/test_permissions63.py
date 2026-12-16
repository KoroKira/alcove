"""Fine-grained sharing permissions (issue #63).

Unit tests pin the role x action matrix and the resolution order
(direct override > folder inheritance > legacy fallback, expiry falls
through). Integration tests prove the same against real PostgreSQL,
plus revocation, guest links, audit entries and the listing boundary.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from application.authorization import (
    PadAction,
    PadRole,
    authorize,
    effective_role,
    role_allows,
)
from application.errors import PermissionDeniedError, ResourceNotFoundError
from application.membership import MembershipService
from application.pads import PadQueryService, pad_content
from application.principal import Principal

ALL_ACTIONS = list(PadAction)

# The whole matrix, spelled out: viewer reads, commenter comments,
# editor writes, admin shares, owner deletes. Pre-#63 rights
# (viewer/editor/owner on read/write/share) are unchanged.
EXPECTED_MATRIX = {
    PadRole.VIEWER: {"read"},
    PadRole.COMMENTER: {"read", "comment"},
    PadRole.EDITOR: {"read", "comment", "write"},
    PadRole.ADMIN: {"read", "comment", "write", "share"},
    PadRole.OWNER: {"read", "comment", "write", "share", "delete"},
    None: set(),
}


@pytest.mark.parametrize("role", list(EXPECTED_MATRIX))
def test_role_action_matrix(role):
    for action in ALL_ACTIONS:
        assert role_allows(role, action) is (action.value in EXPECTED_MATRIX[role]), (
            role,
            action,
        )


class _Result:
    def __init__(self, first=None, scalar=None):
        self._first = first
        self._scalar = scalar

    def first(self):
        return self._first

    def scalar_one(self):
        return self._scalar

    def scalar_one_or_none(self):
        return self._scalar


class _FakeSession:
    """Queued execute() results, in the order effective_role asks."""

    def __init__(self, results):
        self._results = list(results)

    async def execute(self, _stmt):
        assert self._results, "unexpected extra query"
        return self._results.pop(0)


def _pad(owner, **overrides):
    fields = {
        "id": uuid4(),
        "owner_id": owner,
        "folder": None,
        "sharing_policy": "private",
        "whitelist": [],
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


PAST = datetime.now(timezone.utc) - timedelta(days=1)
FUTURE = datetime.now(timezone.utc) + timedelta(days=1)


async def test_direct_grant_overrides_folder_inheritance_both_ways():
    owner, user = uuid4(), uuid4()
    pad = _pad(owner, folder="Maker")
    # Direct viewer beats inherited editor (override can lower).
    session = _FakeSession([_Result(first=("viewer", None))])
    assert await effective_role(session, pad, user) is PadRole.VIEWER
    # Direct admin beats inherited viewer (override can raise).
    session = _FakeSession([_Result(first=("admin", None))])
    assert await effective_role(session, pad, user) is PadRole.ADMIN


async def test_folder_grant_is_inherited_without_direct_grant():
    owner, user = uuid4(), uuid4()
    pad = _pad(owner, folder="Maker")
    session = _FakeSession([
        _Result(first=None),               # no direct grant
        _Result(first=("commenter", None)),  # folder grant
    ])
    assert await effective_role(session, pad, user) is PadRole.COMMENTER
    assert await authorize(
        _FakeSession([_Result(first=None), _Result(first=("commenter", None))]),
        user, pad, PadAction.COMMENT,
    )
    assert not await authorize(
        _FakeSession([_Result(first=None), _Result(first=("commenter", None))]),
        user, pad, PadAction.WRITE,
    )


async def test_expired_grants_fall_through_and_then_grant_nothing():
    owner, user = uuid4(), uuid4()
    pad = _pad(owner, folder="Maker")
    # Expired direct grant falls through to a live folder grant.
    session = _FakeSession([
        _Result(first=("editor", PAST)),
        _Result(first=("viewer", FUTURE)),
    ])
    assert await effective_role(session, pad, user) is PadRole.VIEWER
    # Both expired: nothing, and the legacy whitelist cannot resurrect it
    # (no third query is even made: the expired direct row proves the pad
    # is migrated).
    pad.whitelist = [user]
    pad.sharing_policy = "whitelist"
    session = _FakeSession([
        _Result(first=("editor", PAST)),
        _Result(first=("editor", PAST)),
    ])
    assert await effective_role(session, pad, user) is None


async def test_legacy_whitelist_fallback_unchanged_for_unmigrated_pads():
    owner, user = uuid4(), uuid4()
    pad = _pad(owner, sharing_policy="whitelist", whitelist=[user])
    session = _FakeSession([_Result(first=None), _Result(scalar=False)])
    assert await effective_role(session, pad, user) is PadRole.EDITOR
    # Once any durable member exists, the stale whitelist grants nothing.
    session = _FakeSession([_Result(first=None), _Result(scalar=True)])
    assert await effective_role(session, pad, user) is None


async def test_public_pad_stays_read_only_for_members():
    owner, user = uuid4(), uuid4()
    pad = _pad(owner, sharing_policy="public")
    # Anonymous read, no write/share/delete even before any DB lookup.
    assert await authorize(_FakeSession([]), None, pad, PadAction.READ)
    assert not await authorize(_FakeSession([]), user, pad, PadAction.WRITE)
    assert not await authorize(_FakeSession([]), user, pad, PadAction.SHARE)
    assert not await authorize(_FakeSession([]), user, pad, PadAction.DELETE)
    # Owner keeps everything on a public pad.
    assert await authorize(_FakeSession([]), owner, pad, PadAction.DELETE)


async def test_invalid_role_rows_fail_closed():
    owner, user = uuid4(), uuid4()
    pad = _pad(owner)
    session = _FakeSession([_Result(first=("superuser", None))])
    assert await effective_role(session, pad, user) is None


# -- Integration (real PostgreSQL) ---------------------------------------


async def _seed(session):
    from database.models import PadStore, UserStore

    ids = {name: uuid4() for name in (
        "owner", "viewer", "commenter", "editor", "admin", "stranger",
    )}
    session.add_all([
        UserStore(
            id=user_id,
            username=f"perm63-{name}-{user_id}",
            email=f"perm63-{name}-{user_id}@example.test",
        )
        for name, user_id in ids.items()
    ])
    pad = PadStore(
        id=uuid4(),
        owner_id=ids["owner"],
        display_name="perm63 pad",
        data={"content": "hello", "format": "markdown"},
        sharing_policy="whitelist",
        whitelist=[],
        pad_type="document",
        folder="Maker",
    )
    session.add(pad)
    await session.commit()
    return ids, pad


@pytest.mark.integration
async def test_fine_grained_matrix_inheritance_override_revocation(integration_session):
    from database.models import AuditEventStore

    ids, pad = await _seed(integration_session)
    service = MembershipService(integration_session)
    owner = Principal(id=ids["owner"], username="owner")
    await service.ensure_owner(pad.id, ids["owner"])
    await integration_session.commit()
    for role in ("viewer", "commenter", "editor", "admin"):
        await service.add_member(owner, pad.id, ids[role], role)

    for name, role in [
        ("owner", PadRole.OWNER), ("admin", PadRole.ADMIN),
        ("editor", PadRole.EDITOR), ("commenter", PadRole.COMMENTER),
        ("viewer", PadRole.VIEWER), ("stranger", None),
    ]:
        for action in ALL_ACTIONS:
            allowed = await authorize(integration_session, ids[name], pad, action)
            assert allowed is (action.value in EXPECTED_MATRIX[role]), (name, action)

    # Admin manages sharing but cannot delete; editor cannot share.
    admin = Principal(id=ids["admin"])
    await service.add_member(admin, pad.id, ids["stranger"], "viewer")
    assert await authorize(integration_session, ids["stranger"], pad, PadAction.READ)
    with pytest.raises(PermissionDeniedError):
        await service.add_member(
            Principal(id=ids["editor"]), pad.id, ids["stranger"], "editor"
        )
    assert not await authorize(integration_session, ids["admin"], pad, PadAction.DELETE)

    # Revocation is immediate.
    await service.remove_member(owner, pad.id, ids["stranger"])
    assert not await authorize(integration_session, ids["stranger"], pad, PadAction.READ)

    # Folder inheritance: a fresh pad in the same folder inherits the
    # folder grant; a direct grant on that pad overrides it downwards.
    from database.models import PadStore

    sibling = PadStore(
        id=uuid4(), owner_id=ids["owner"], display_name="sibling",
        data={"content": "", "format": "markdown"},
        sharing_policy="private", whitelist=[], pad_type="document",
        folder="Maker",
    )
    integration_session.add(sibling)
    await integration_session.commit()
    await service.ensure_owner(sibling.id, ids["owner"])
    await integration_session.commit()
    await service.add_folder_member(owner, "Maker", ids["stranger"], "editor")
    assert await authorize(integration_session, ids["stranger"], sibling, PadAction.WRITE)
    # Inherited grants show up in the pad member list, marked as folder.
    members = await service.list_members(owner, sibling.id)
    inherited = [m for m in members if m["user_id"] == ids["stranger"]]
    assert inherited and inherited[0]["source"] == "folder"
    # The sibling is in the stranger's accessible listing.
    listed = await PadQueryService(integration_session).list_pads(ids["stranger"])
    assert str(sibling.id) in {item["id"] for item in listed}
    # Per-pad override lowers editor to viewer on this pad only.
    await service.add_member(owner, sibling.id, ids["stranger"], "viewer")
    assert await authorize(integration_session, ids["stranger"], sibling, PadAction.READ)
    assert not await authorize(integration_session, ids["stranger"], sibling, PadAction.WRITE)
    # Removing the override restores inheritance; removing the folder
    # grant revokes everywhere.
    await service.remove_member(owner, sibling.id, ids["stranger"])
    assert await authorize(integration_session, ids["stranger"], sibling, PadAction.WRITE)
    await service.remove_folder_member(owner, "Maker", ids["stranger"])
    assert not await authorize(integration_session, ids["stranger"], sibling, PadAction.READ)

    # Expiry: a grant expiring in the past is refused at write time, and
    # a stored expired grant authorizes nothing.
    with pytest.raises(Exception):
        await service.add_member(
            owner, pad.id, ids["stranger"], "editor",
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        )
    await service.add_member(
        owner, pad.id, ids["stranger"], "editor",
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
    )
    assert await authorize(integration_session, ids["stranger"], pad, PadAction.WRITE)
    from database.models import PadMemberStore

    row = (await integration_session.execute(
        select(PadMemberStore).where(
            PadMemberStore.pad_id == pad.id,
            PadMemberStore.user_id == ids["stranger"],
        )
    )).scalar_one()
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    await integration_session.commit()
    assert not await authorize(integration_session, ids["stranger"], pad, PadAction.READ)

    # Every permission change above left an audit entry.
    actions = (await integration_session.execute(
        select(AuditEventStore.action).where(
            AuditEventStore.actor_user_id.in_([ids["owner"], ids["admin"]])
        )
    )).scalars().all()
    for expected in (
        "pad.member.upserted", "pad.member.removed",
        "folder.member.upserted", "folder.member.removed",
    ):
        assert expected in actions, actions


@pytest.mark.integration
async def test_guest_share_links_lifecycle(integration_session):
    ids, pad = await _seed(integration_session)
    service = MembershipService(integration_session)
    owner = Principal(id=ids["owner"])
    await service.ensure_owner(pad.id, ids["owner"])
    await integration_session.commit()

    link, token = await service.create_share_link(
        owner, pad_id=pad.id, role="commenter",
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    assert token and token not in (link.token_hash,)
    resolved = await service.resolve_share_link(token)
    assert resolved["role"] == "commenter"
    assert [p.id for p in resolved["pads"]] == [pad.id]

    # Folder link lists the folder pads and resolves a single one.
    folder_link, folder_token = await service.create_share_link(
        owner, folder="Maker", role="viewer"
    )
    resolved = await service.resolve_share_link(folder_token)
    assert resolved["folder"] == "Maker"
    assert pad.id in {p.id for p in resolved["pads"]}
    resolved = await service.resolve_share_link(folder_token, pad.id)
    assert [p.id for p in resolved["pads"]] == [pad.id]

    # Revoked, expired and unknown tokens are indistinguishable.
    await service.revoke_share_link(owner, link.id)
    for bad in (token, "not-a-real-token"):
        with pytest.raises(ResourceNotFoundError):
            await service.resolve_share_link(bad)
    folder_link.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    await integration_session.commit()
    with pytest.raises(ResourceNotFoundError):
        await service.resolve_share_link(folder_token)

    # Write-capable link roles are refused.
    with pytest.raises(Exception):
        await service.create_share_link(owner, pad_id=pad.id, role="editor")
    # Non-admins cannot create links.
    with pytest.raises(PermissionDeniedError):
        await service.create_share_link(
            Principal(id=ids["stranger"]), pad_id=pad.id, role="viewer"
        )


@pytest.mark.integration
async def test_policy_transition_keeps_read_roles_drops_write_roles(integration_session):
    ids, pad = await _seed(integration_session)
    service = MembershipService(integration_session)
    owner = Principal(id=ids["owner"])
    await service.ensure_owner(pad.id, ids["owner"])
    await integration_session.commit()
    for role in ("viewer", "commenter", "editor", "admin"):
        await service.add_member(owner, pad.id, ids[role], role)
    await service.set_policy(owner, pad.id, "public")
    # Editor/admin grants are gone (public = read-only), viewer/commenter
    # grants survive, exactly extending the pre-#63 editor/viewer rule.
    assert await effective_role(integration_session, pad, ids["editor"]) is None
    assert await effective_role(integration_session, pad, ids["admin"]) is None
    assert await effective_role(integration_session, pad, ids["viewer"]) is PadRole.VIEWER
    assert await effective_role(integration_session, pad, ids["commenter"]) is PadRole.COMMENTER
    assert await authorize(integration_session, ids["commenter"], pad, PadAction.COMMENT)
    assert not await authorize(integration_session, ids["commenter"], pad, PadAction.WRITE)


def test_guest_canvas_content_keeps_shapes_drops_per_user_app_state():
    """Guest canvas rendering (#63) reuses the resolve payload: shapes
    and inline files are there, but no user's appState leaks through
    the nil guest viewer id."""
    from uuid import UUID

    owner_id = uuid4()
    pad = SimpleNamespace(
        pad_type="canvas",
        updated_at=None,
        data={
            "elements": [
                {"id": "rect-1", "type": "rectangle", "x": 0, "y": 0},
                {"id": "label", "type": "text", "text": "Caloduc"},
            ],
            "files": {"f1": {"id": "f1", "dataURL": "data:image/png;base64,AAAA"}},
            "appState": {str(owner_id): {"viewBackgroundColor": "#000000",
                                         "selectedElementIds": {"rect-1": True}}},
        },
    )
    content = pad_content(pad, UUID(int=0))
    assert [e["id"] for e in content["elements"]] == ["rect-1", "label"]
    assert content["files"]["f1"]["dataURL"].startswith("data:image/")
    assert content["appState"] == {}
    # The cached domain object is not mutated by the read.
    assert str(owner_id) in pad.data["appState"]
