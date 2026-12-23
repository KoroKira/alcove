"""Total revocation, proven (collaboration lot 2, tranche 0).

The three gestures — remove a workspace member, revoke a guest link,
revoke an agent — must cut every channel in under five seconds:
open HTTP session (next request), open WebSocket (revocation bus,
not the 30 s periodic check), pending agent proposals and descendant
mandates, with the effect announced before confirmation (preview
counts) and a workspace journal entry for each gesture.

Unit tests pin the bus/mutation-frame behaviour with fakes; the
integration tests run the real cascade against PostgreSQL.
"""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from application.principal import Principal
from application.revocation import event_affects, revocation_event
from routers import ws_router

FUTURE = datetime.now(timezone.utc) + timedelta(days=30)


def _factory(session):
    @asynccontextmanager
    async def _ctx():
        yield session

    return lambda: _ctx()


# ── Revocation bus matching ──────────────────────────────────────────


def test_event_affects_only_the_revoked_user_or_credential():
    user_id, token_id, other = uuid4(), uuid4(), uuid4()
    member_event = revocation_event(
        "workspace_member_removed", user_id=user_id, workspace_id=uuid4())
    assert event_affects(member_event, user_id=user_id, token_id=None)
    assert not event_affects(member_event, user_id=other, token_id=None)

    agent_event = revocation_event(
        "agent_revoked", user_id=other, credential_id=token_id)
    assert event_affects(agent_event, user_id=user_id, token_id=token_id)
    assert not event_affects(agent_event, user_id=user_id, token_id=uuid4())

    link_event = revocation_event("share_link_revoked", pad_id=uuid4())
    assert not event_affects(link_event, user_id=user_id, token_id=token_id)


class _FakeWebSocket:
    def __init__(self):
        self.closed = None
        outer = self

        class _State:
            @property
            def CONNECTED(self):  # noqa: N802 - mirrors starlette usage
                return outer.closed is None

        self.client_state = _State()

    async def close(self, code=1000, reason=""):
        self.closed = (code, reason)


class _FakePubSub:
    def __init__(self, queue):
        self._queue = queue
        self.subscribed = None

    async def subscribe(self, channel):
        self.subscribed = channel

    async def get_message(self, ignore_subscribe_messages=True, timeout=1.0):
        try:
            data = await asyncio.wait_for(self._queue.get(), timeout=timeout)
        except asyncio.TimeoutError:
            return None
        return {"type": "message", "data": data}

    async def unsubscribe(self, channel):
        pass

    async def close(self):
        pass


def test_open_websocket_closed_by_revocation_bus_under_five_seconds(monkeypatch):
    """Session ouverte + WebSocket ouvert : la révocation ferme le
    socket via le bus, sans attendre le check périodique de 30 s."""
    pad_id, user_id = uuid4(), uuid4()
    user = Principal(id=user_id, username="member")
    websocket = _FakeWebSocket()
    queue: asyncio.Queue = asyncio.Queue()
    pubsub = _FakePubSub(queue)
    redis_client = SimpleNamespace(pubsub=lambda: pubsub)
    monkeypatch.setattr(
        ws_router, "check_pad_access",
        AsyncMock(return_value=(False, "Pad not found")))
    monkeypatch.setattr(ws_router, "publish_event_to_redis", AsyncMock())

    async def scenario():
        task = asyncio.create_task(ws_router.watch_revocation_events(
            websocket, pad_id, user, redis_client, "stream", "conn",
            _factory(AsyncMock()),
        ))
        await asyncio.sleep(0.05)  # subscription in place
        started = time.perf_counter()
        await queue.put(json.dumps(revocation_event(
            "workspace_member_removed", user_id=user_id,
            workspace_id=uuid4())))
        await asyncio.wait_for(task, timeout=5)
        return time.perf_counter() - started

    elapsed = asyncio.run(scenario())
    assert websocket.closed is not None and websocket.closed[0] == 4003
    assert elapsed < 5, f"revocation took {elapsed:.3f}s"
    print(f"\nrevocation bus -> WS close: {elapsed * 1000:.1f} ms")


def test_websocket_kept_open_when_recheck_still_allows(monkeypatch):
    """Un événement qui concerne l'utilisateur mais pas ce pad (ses
    propres pads, un autre espace) ne ferme pas le socket."""
    pad_id, user_id = uuid4(), uuid4()
    user = Principal(id=user_id, username="member")
    websocket = _FakeWebSocket()
    queue: asyncio.Queue = asyncio.Queue()
    redis_client = SimpleNamespace(pubsub=lambda: _FakePubSub(queue))
    monkeypatch.setattr(
        ws_router, "check_pad_access", AsyncMock(return_value=(True, None)))
    monkeypatch.setattr(ws_router, "publish_event_to_redis", AsyncMock())

    async def scenario():
        task = asyncio.create_task(ws_router.watch_revocation_events(
            websocket, pad_id, user, redis_client, "stream", "conn",
            _factory(AsyncMock()),
        ))
        await asyncio.sleep(0.05)
        await queue.put(json.dumps(revocation_event(
            "workspace_member_removed", user_id=user_id,
            workspace_id=uuid4())))
        await asyncio.sleep(0.2)
        assert websocket.closed is None
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())


def test_revoked_api_token_cannot_write_through_open_websocket(monkeypatch):
    """Trame mutante après révocation de l'agent : refusée tout de
    suite, même si le rôle pad autoriserait encore l'écriture."""
    pad_id, token_id = uuid4(), uuid4()
    user = Principal(
        id=uuid4(), auth_type="api_token", token_id=token_id,
        scopes=frozenset({"pads:read", "pads:write"}))
    session = AsyncMock()
    session.get.return_value = SimpleNamespace(
        owner_id=uuid4(), sharing_policy="private", whitelist=[])

    class _InactiveTokens:
        def __init__(self, _session):
            pass

        async def is_active(self, _principal):
            return False

    monkeypatch.setattr(ws_router, "ApiTokenService", _InactiveTokens)
    monkeypatch.setattr(ws_router, "authorize_write", AsyncMock(return_value=True))
    publish = AsyncMock()
    monkeypatch.setattr(ws_router, "publish_event_to_redis", publish)

    accepted = asyncio.run(ws_router._handle_received_data(
        json.dumps({"type": "scene_update", "data": {"elements": []}}),
        pad_id, user, AsyncMock(), "stream", "connection",
        _factory(session),
    ))
    assert accepted is False
    publish.assert_not_awaited()


# ── Integration: the real cascade ────────────────────────────────────


async def _seed_user(session, name):
    from database.models.user_model import UserStore

    user_id = uuid4()
    user = UserStore(
        id=user_id,
        username=f"revoke-{name}-{user_id}",
        email=f"revoke-{name}-{user_id}@example.test",
    )
    session.add(user)
    await session.flush()
    return user


async def _cleanup(session, user_ids, workspace_ids):
    from database.models.audit_event_model import AuditEventStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import WorkspaceStore

    await session.execute(delete(AuditEventStore).where(
        AuditEventStore.actor_user_id.in_(user_ids)))
    await session.execute(delete(UserStore).where(UserStore.id.in_(user_ids)))
    await session.execute(delete(WorkspaceStore).where(
        WorkspaceStore.id.in_(workspace_ids)))
    await session.commit()


def _proposal(owner_id, source, credential_id, workspace_id):
    from database.models.agent_proposal_model import AgentWriteProposalStore

    return AgentWriteProposalStore(
        owner_id=owner_id, source=source, credential_id=credential_id,
        credential_name="agent", operation="write_note", arguments={},
        workspace_id=workspace_id, scopes=[], preview={},
        dedupe_hash=uuid4().hex + uuid4().hex, status="pending",
        expires_at=FUTURE,
    )


@pytest.mark.integration
async def test_workspace_member_removal_is_total_and_journalised(
        integration_session, monkeypatch):
    from application.authorization import PadAction, authorize
    from database.models.agent_proposal_model import AgentWriteProposalStore
    from database.models.api_token_model import ApiTokenStore
    from database.models.audit_event_model import AuditEventStore
    from database.models.mcp_api_key_model import McpApiKey
    from database.models.pad_member_model import PadMemberStore
    from database.models.pad_model import PadStore
    from database.models.sharing_model import FolderMemberStore, ShareLinkStore
    from database.models.workspace_model import (
        WorkspaceMemberStore, WorkspaceStore)
    from routers import workspaces_router

    session = integration_session
    published = []
    monkeypatch.setattr(
        workspaces_router, "publish_revocation",
        AsyncMock(side_effect=lambda event: published.append(event)))

    owner = await _seed_user(session, "owner")
    member = await _seed_user(session, "member")
    ws = WorkspaceStore(name="Équipe", owner_id=owner.id, is_default=False)
    member_default = WorkspaceStore(
        name="Perso membre", owner_id=member.id, is_default=True)
    session.add_all([ws, member_default])
    await session.flush()
    session.add_all([
        WorkspaceMemberStore(workspace_id=ws.id, user_id=owner.id, role="owner"),
        WorkspaceMemberStore(workspace_id=ws.id, user_id=member.id, role="editor"),
        WorkspaceMemberStore(
            workspace_id=member_default.id, user_id=member.id, role="owner"),
    ])
    member.active_workspace_id = ws.id

    def pad(owner_id, name, workspace_id, folder=None, whitelist=None):
        row = PadStore(
            owner_id=owner_id, display_name=name,
            data={"content": "x", "format": "markdown"},
            sharing_policy="whitelist", whitelist=whitelist or [],
            pad_type="document", workspace_id=workspace_id, folder=folder)
        session.add(row)
        return row

    shared = pad(owner.id, "Partagé", ws.id, folder="Maker",
                 whitelist=[member.id])
    own = pad(member.id, "À moi", ws.id)
    await session.flush()
    session.add_all([
        PadMemberStore(pad_id=shared.id, user_id=owner.id, role="owner"),
        PadMemberStore(pad_id=shared.id, user_id=member.id, role="editor"),
        PadMemberStore(pad_id=own.id, user_id=member.id, role="owner"),
        FolderMemberStore(owner_id=owner.id, folder="Maker",
                          user_id=member.id, role="viewer"),
        ShareLinkStore(owner_id=owner.id, pad_id=shared.id,
                       token_hash=uuid4().hex + uuid4().hex, role="viewer",
                       created_by=member.id),
        ShareLinkStore(owner_id=owner.id, pad_id=shared.id,
                       token_hash=uuid4().hex + uuid4().hex, role="viewer",
                       created_by=owner.id),
    ])
    mcp_root = McpApiKey(
        owner_id=member.id, public_id=f"pk_{uuid4().hex[:20]}",
        secret_hash=uuid4().hex, name="agent mcp", scopes=["read", "write"],
        workspace_id=ws.id, allow_delegation=True)
    api_root = ApiTokenStore(
        user_id=member.id, name="agent api",
        token_prefix=f"tok_{uuid4().hex[:16]}", token_hash=uuid4().hex,
        scopes=["pads:read", "pads:write"], expires_at=FUTURE,
        workspace_id=ws.id, allow_delegation=True)
    api_unbound = ApiTokenStore(
        user_id=member.id, name="agent libre",
        token_prefix=f"tok_{uuid4().hex[:16]}", token_hash=uuid4().hex,
        scopes=["pads:read"], expires_at=FUTURE, workspace_id=None)
    session.add_all([mcp_root, api_root, api_unbound])
    await session.flush()
    mcp_child = McpApiKey(
        owner_id=member.id, public_id=f"pk_{uuid4().hex[:20]}",
        secret_hash=uuid4().hex, name="délégué mcp", scopes=["read"],
        workspace_id=ws.id, delegated_from_id=mcp_root.id, delegation_depth=1)
    api_child = ApiTokenStore(
        user_id=member.id, name="délégué api",
        token_prefix=f"tok_{uuid4().hex[:16]}", token_hash=uuid4().hex,
        scopes=["pads:read"], expires_at=FUTURE, workspace_id=ws.id,
        delegated_from_id=api_root.id, delegation_depth=1)
    session.add_all([mcp_child, api_child])
    await session.flush()
    proposals = [
        _proposal(member.id, "mcp", mcp_root.id, ws.id),
        _proposal(member.id, "api_token", api_child.id, ws.id),
        _proposal(member.id, "api_token", api_unbound.id, ws.id),
        _proposal(member.id, "api_token", api_unbound.id, member_default.id),
    ]
    session.add_all(proposals)
    await session.commit()

    owner_session = SimpleNamespace(id=owner.id, username="owner", email="")
    cleanup_ids = ([owner.id, member.id], [ws.id, member_default.id])
    try:
        # Effet annoncé avant confirmation : l'aperçu compte tout.
        preview = await workspaces_router.get_member_revocation_preview(
            ws.id, member.id, user=owner_session, session=session)
        assert preview == {
            "pad_grants": 1, "folder_grants": 1, "share_links": 1,
            "credentials": 2, "descendant_mandates": 2,
            "pending_proposals": 3, "own_pads_kept": 1,
        }, preview

        started = time.perf_counter()
        await workspaces_router.remove_member(
            ws.id, member.id, user=owner_session, session=session)
        elapsed = time.perf_counter() - started
        assert elapsed < 5, f"member removal took {elapsed:.3f}s"
        print(f"\nworkspace member total revocation: {elapsed * 1000:.1f} ms")

        # Session ouverte : la requête suivante ne voit plus rien.
        assert not await authorize(session, member.id, shared, PadAction.READ)
        assert await authorize(session, member.id, own, PadAction.READ)
        grants = (await session.execute(select(PadMemberStore).where(
            PadMemberStore.user_id == member.id))).scalars().all()
        assert [g.pad_id for g in grants] == [own.id]
        assert (await session.execute(select(FolderMemberStore).where(
            FolderMemberStore.user_id == member.id))).scalars().all() == []
        shared_row = await session.get(PadStore, shared.id)
        assert member.id not in (shared_row.whitelist or [])

        links = (await session.execute(select(ShareLinkStore).where(
            ShareLinkStore.pad_id == shared.id))).scalars().all()
        by_creator = {link.created_by: link for link in links}
        assert by_creator[member.id].revoked_at is not None
        assert by_creator[owner.id].revoked_at is None

        for model, row_id, revoked in [
            (McpApiKey, mcp_root.id, True), (McpApiKey, mcp_child.id, True),
            (ApiTokenStore, api_root.id, True),
            (ApiTokenStore, api_child.id, True),
            (ApiTokenStore, api_unbound.id, False),
        ]:
            row = await session.get(model, row_id)
            assert (row.revoked_at is not None) is revoked, (model, row_id)

        statuses = [(await session.get(AgentWriteProposalStore, p.id)).status
                    for p in proposals]
        assert statuses == ["cancelled", "cancelled", "cancelled", "pending"]

        member_row = await session.get(type(member), member.id)
        assert member_row.active_workspace_id == member_default.id
        assert (await session.execute(select(WorkspaceMemberStore).where(
            WorkspaceMemberStore.workspace_id == ws.id,
            WorkspaceMemberStore.user_id == member.id,
        ))).scalar_one_or_none() is None

        # Journal d'espace : le geste et ses décomptes, workspace_id posé.
        journal = (await session.execute(select(AuditEventStore).where(
            AuditEventStore.action == "workspace.member.removed",
            AuditEventStore.resource_id == ws.id,
        ))).scalars().all()
        assert len(journal) == 1
        metadata = journal[0].event_metadata
        assert metadata["workspace_id"] == str(ws.id)
        assert metadata["user_id"] == str(member.id)
        assert metadata["pad_grants"] == 1
        assert metadata["credentials"] == 2
        assert metadata["descendant_mandates"] == 2
        assert metadata["pending_proposals"] == 3

        assert published and published[0]["kind"] == "workspace_member_removed"
        assert published[0]["user_id"] == str(member.id)
        assert published[0]["workspace_id"] == str(ws.id)
    finally:
        await session.rollback()
        await _cleanup(session, *cleanup_ids)


@pytest.mark.integration
async def test_pad_member_link_and_agent_revocation_journal_and_bus(
        integration_session, monkeypatch):
    from application import membership as membership_module
    from application.api_tokens import ApiTokenService
    from application.errors import ResourceNotFoundError
    from application.membership import MembershipService
    from database.models.agent_proposal_model import AgentWriteProposalStore
    from database.models.api_token_model import ApiTokenStore
    from database.models.audit_event_model import AuditEventStore
    from database.models.mcp_api_key_model import McpApiKey
    from database.models.pad_model import PadStore
    from database.models.workspace_model import (
        WorkspaceMemberStore, WorkspaceStore)
    from services import mcp_api_key_service

    session = integration_session
    published = []

    async def capture(event):
        published.append(event)

    monkeypatch.setattr(membership_module, "publish_revocation", capture)
    import application.api_tokens as api_tokens_module
    monkeypatch.setattr(api_tokens_module, "publish_revocation", capture)
    monkeypatch.setattr(mcp_api_key_service, "publish_revocation", capture)

    owner = await _seed_user(session, "owner2")
    member = await _seed_user(session, "member2")
    ws = WorkspaceStore(name="Équipe 2", owner_id=owner.id, is_default=False)
    session.add(ws)
    await session.flush()
    session.add_all([
        WorkspaceMemberStore(workspace_id=ws.id, user_id=owner.id, role="owner"),
        WorkspaceMemberStore(workspace_id=ws.id, user_id=member.id, role="editor"),
    ])
    pad = PadStore(
        owner_id=owner.id, display_name="Doc",
        data={"content": "x", "format": "markdown"},
        sharing_policy="whitelist", whitelist=[], pad_type="document",
        workspace_id=ws.id)
    session.add(pad)
    await session.commit()

    service = MembershipService(session)
    owner_principal = Principal(id=owner.id, username="owner")
    cleanup_ids = ([owner.id, member.id], [ws.id])
    try:
        await service.ensure_owner(pad.id, owner.id)
        await session.commit()
        await service.add_member(owner_principal, pad.id, member.id, "editor")
        link, token = await service.create_share_link(
            owner_principal, pad_id=pad.id, role="commenter",
            expires_at=FUTURE)
        assert (await service.resolve_share_link(token))["role"] == "commenter"

        started = time.perf_counter()
        await service.remove_member(owner_principal, pad.id, member.id)
        await service.revoke_share_link(owner_principal, link.id)
        elapsed = time.perf_counter() - started
        assert elapsed < 5
        print(f"\npad member + link revocation: {elapsed * 1000:.1f} ms")
        with pytest.raises(ResourceNotFoundError):
            await service.resolve_share_link(token)

        # Agent API : mandat délégué + proposition en attente.
        api_root = ApiTokenStore(
            user_id=owner.id, name="agent", token_prefix=f"tok_{uuid4().hex[:16]}",
            token_hash=uuid4().hex, scopes=["pads:read", "pads:write"],
            expires_at=FUTURE, workspace_id=ws.id, allow_delegation=True)
        session.add(api_root)
        await session.flush()
        api_child = ApiTokenStore(
            user_id=owner.id, name="délégué",
            token_prefix=f"tok_{uuid4().hex[:16]}", token_hash=uuid4().hex,
            scopes=["pads:read"], expires_at=FUTURE, workspace_id=ws.id,
            delegated_from_id=api_root.id, delegation_depth=1)
        session.add(api_child)
        await session.flush()
        proposal = _proposal(owner.id, "api_token", api_child.id, ws.id)
        session.add(proposal)
        await session.commit()

        started = time.perf_counter()
        assert await ApiTokenService(session).revoke(owner_principal, api_root.id)
        elapsed = time.perf_counter() - started
        assert elapsed < 5
        print(f"agent revocation cascade: {elapsed * 1000:.1f} ms")
        assert (await session.get(ApiTokenStore, api_child.id)).revoked_at
        assert (await session.get(
            AgentWriteProposalStore, proposal.id)).status == "cancelled"

        # Agent MCP : même cascade.
        mcp_root = McpApiKey(
            owner_id=owner.id, public_id=f"pk_{uuid4().hex[:20]}",
            secret_hash=uuid4().hex, name="mcp", scopes=["read", "write"],
            workspace_id=ws.id, allow_delegation=True)
        session.add(mcp_root)
        await session.flush()
        mcp_child = McpApiKey(
            owner_id=owner.id, public_id=f"pk_{uuid4().hex[:20]}",
            secret_hash=uuid4().hex, name="mcp délégué", scopes=["read"],
            workspace_id=ws.id, delegated_from_id=mcp_root.id,
            delegation_depth=1)
        session.add(mcp_child)
        await session.commit()
        assert await mcp_api_key_service.revoke_api_key(
            session, mcp_root.public_id)
        assert (await session.get(McpApiKey, mcp_child.id)).revoked_at

        kinds = [event["kind"] for event in published]
        assert kinds == [
            "pad_member_removed", "share_link_revoked",
            "agent_revoked", "agent_revoked",
        ], kinds

        journal = (await session.execute(select(AuditEventStore).where(
            AuditEventStore.actor_user_id == owner.id))).scalars().all()
        by_action = {}
        for entry in journal:
            by_action.setdefault(entry.action, []).append(entry)
        for action in ("pad.member.removed", "share_link.revoked"):
            entries = by_action[action]
            assert entries[0].event_metadata["workspace_id"] == str(ws.id)
        assert by_action["api_token.revoked"]
        assert by_action["mcp_key.revoked"]
    finally:
        await session.rollback()
        await _cleanup(session, *cleanup_ids)
