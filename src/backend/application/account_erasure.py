"""Account erasure end to end (issue #259, Agent + Europe Compliant P0).

Deleting an account must erase the person, not the team. Rules, in one
transaction (Keycloak identity removal happens before, see the router):

- Personal pads (no other pad member, workspace has no other member)
  are hard-deleted with their versions, embeddings (RAG), comments and
  share links. Nothing soft: no trash row survives.
- Shared pads owned by the departing user are *transferred*, never
  silently deleted: ownership goes to the strongest remaining pad
  member (admin, then editor, commenter, viewer), else to the
  strongest remaining workspace member. The pad_member owner row moves
  with it.
- Workspaces owned by the departing user follow the same rule: shared
  ones transfer to the strongest remaining member (and lose
  ``is_default`` so the new owner keeps exactly one default), solo
  ones are deleted once their pads are gone.
- Everything personal goes: API tokens, MCP keys, webhooks and their
  deliveries, notifications (received and sent as actor), preferences,
  AI conversations, flashcards and review events, idempotency records,
  folder grants, share links, memberships, invitations created by or
  addressed to the user, and the user row itself.
- Comments the user wrote on other people's pads are hard-deleted;
  replies by others are re-rooted first so their words survive.
  Mentions of the user are scrubbed from remaining comments, the user
  is removed from pad whitelists, and ``resolved_by`` is nulled.
- Audit events where the user was the actor (including agent/MCP
  actions under their tokens) are deleted; a single anonymised
  tombstone (counts only, no identifier) proves the erasure happened.

What this cannot erase instantly is bounded in docs/ACCOUNT_ERASURE.md:
backups and host logs rotate out on the documented schedule.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from application.workspaces import ensure_default_workspace
from database.models.agent_proposal_model import AgentWriteProposalStore
from database.models.api_token_model import ApiTokenStore
from database.models.audit_event_model import AuditEventStore
from database.models.conversation_model import AIConversation
from database.models.embedding_model import PadEmbedding
from database.models.flashcard_model import FlashcardStore, ReviewEventStore
from database.models.graph_pin_model import (
    GraphPinStore,
    GraphThemePinStore,
)
from database.models.idempotency_model import IdempotencyRecordStore
from database.models.invitation_model import InvitationRequestStore, InvitationStore
from database.models.mcp_api_key_model import McpApiKey
from database.models.notification_model import (
    NotificationPreferenceStore,
    NotificationStore,
)
from database.models.pad_attachment_chunk_model import PadAttachmentChunkStore
from database.models.pad_comment_model import PadCommentStore
from database.models.pad_member_model import PadMemberStore
from database.models.pad_model import PadStore
from database.models.sharing_model import FolderMemberStore, ShareLinkStore
from database.models.user_model import UserStore
from database.models.version_model import PadVersion
from database.models.webhook_model import WebhookDeliveryStore, WebhookStore
from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore

_PAD_ROLE_RANK = {"admin": 0, "editor": 1, "commenter": 2, "viewer": 3}
_WS_ROLE_RANK = {"admin": 0, "editor": 1, "viewer": 2}


class AccountNotFound(Exception):
    pass


def _same_id(user_id: UUID, values) -> bool:
    """UUID equality tolerant of dashed/hex/string storage shapes."""
    target = user_id.hex
    return any(str(v).replace("-", "").lower() == target for v in values)


async def _count(session: AsyncSession, stmt) -> int:
    return int((await session.execute(stmt)).scalar() or 0)


async def _workspace_members(session, workspace_id):
    rows = (await session.execute(
        select(WorkspaceMemberStore.user_id, WorkspaceMemberStore.role)
        .where(WorkspaceMemberStore.workspace_id == workspace_id)
    )).all()
    return [(r.user_id, r.role) for r in rows]


def _best(members, ranks, exclude):
    candidates = [(uid, role) for uid, role in members if uid != exclude]
    if not candidates:
        return None
    candidates.sort(key=lambda item: (ranks.get(item[1], 9), str(item[0])))
    return candidates[0][0]


async def _plan(session: AsyncSession, user_id: UUID) -> dict[str, Any]:
    """Classify owned pads/workspaces into delete vs transfer."""
    pads = (await session.execute(
        select(PadStore.id, PadStore.workspace_id)
        .where(PadStore.owner_id == user_id)
    )).all()
    delete_pads, transfer_pads = [], []
    ws_members_cache: dict[UUID, list] = {}
    for pad in pads:
        pad_members = (await session.execute(
            select(PadMemberStore.user_id, PadMemberStore.role)
            .where(PadMemberStore.pad_id == pad.id)
        )).all()
        heir = _best([(r.user_id, r.role) for r in pad_members],
                     _PAD_ROLE_RANK, user_id)
        if heir is None and pad.workspace_id is not None:
            if pad.workspace_id not in ws_members_cache:
                ws_members_cache[pad.workspace_id] = await _workspace_members(
                    session, pad.workspace_id)
            heir = _best(ws_members_cache[pad.workspace_id],
                         _WS_ROLE_RANK, user_id)
        if heir is None:
            delete_pads.append(pad.id)
        else:
            transfer_pads.append((pad.id, heir))

    workspaces = (await session.execute(
        select(WorkspaceStore.id).where(WorkspaceStore.owner_id == user_id)
    )).scalars().all()
    delete_ws, transfer_ws = [], []
    for ws_id in workspaces:
        members = ws_members_cache.get(ws_id)
        if members is None:
            members = await _workspace_members(session, ws_id)
        heir = _best(members, _WS_ROLE_RANK, user_id)
        if heir is None:
            delete_ws.append(ws_id)
        else:
            transfer_ws.append((ws_id, heir))
    return {
        "delete_pads": delete_pads,
        "transfer_pads": transfer_pads,
        "delete_workspaces": delete_ws,
        "transfer_workspaces": transfer_ws,
    }


async def erasure_preview(session: AsyncSession, user_id: UUID) -> dict[str, Any]:
    """Counts shown before the point of no return. No other user's data."""
    user = (await session.execute(
        select(UserStore.id).where(UserStore.id == user_id)
    )).scalar_one_or_none()
    if user is None:
        raise AccountNotFound
    plan = await _plan(session, user_id)
    counts = {}
    for key, model, column in [
        ("api_tokens", ApiTokenStore, ApiTokenStore.user_id),
        ("mcp_keys", McpApiKey, McpApiKey.owner_id),
        ("webhooks", WebhookStore, WebhookStore.owner_id),
        ("notifications", NotificationStore, NotificationStore.user_id),
        ("ai_conversations", AIConversation, AIConversation.owner_id),
        ("flashcards", FlashcardStore, FlashcardStore.owner_id),
        ("comments", PadCommentStore, PadCommentStore.author_id),
        ("graph_pins", GraphPinStore, GraphPinStore.user_id),
        ("graph_theme_pins", GraphThemePinStore,
         GraphThemePinStore.user_id),
    ]:
        counts[key] = await _count(
            session, select(func.count()).select_from(model)
            .where(column == user_id))
    return {
        "pads_deleted": len(plan["delete_pads"]),
        "pads_transferred": len(plan["transfer_pads"]),
        "workspaces_deleted": len(plan["delete_workspaces"]),
        "workspaces_transferred": len(plan["transfer_workspaces"]),
        **counts,
    }


async def _delete(session, model, where) -> int:
    result = await session.execute(delete(model).where(where))
    return int(result.rowcount or 0)


async def erase_account(session: AsyncSession, user_id: UUID) -> dict[str, Any]:
    """Erase one account. Caller commits; raises AccountNotFound."""
    user = (await session.execute(
        select(UserStore.id, UserStore.email).where(UserStore.id == user_id)
    )).first()
    if user is None:
        raise AccountNotFound
    email = user.email
    plan = await _plan(session, user_id)
    report: dict[str, Any] = {
        "pads_deleted": len(plan["delete_pads"]),
        "pads_transferred": len(plan["transfer_pads"]),
        "workspaces_deleted": len(plan["delete_workspaces"]),
        "workspaces_transferred": len(plan["transfer_workspaces"]),
    }

    # 1. Transfer shared workspaces, then shared pads.
    for ws_id, heir in plan["transfer_workspaces"]:
        await session.execute(
            update(WorkspaceStore).where(WorkspaceStore.id == ws_id)
            .values(owner_id=heir, is_default=False))
        await session.execute(
            update(WorkspaceMemberStore)
            .where(WorkspaceMemberStore.workspace_id == ws_id,
                   WorkspaceMemberStore.user_id == heir)
            .values(role="owner"))
    for pad_id, heir in plan["transfer_pads"]:
        await session.execute(
            update(PadStore).where(PadStore.id == pad_id)
            .values(owner_id=heir))
        existing = (await session.execute(
            select(PadMemberStore.id).where(
                PadMemberStore.pad_id == pad_id,
                PadMemberStore.user_id == heir)
        )).scalar_one_or_none()
        if existing is None:
            session.add(PadMemberStore(pad_id=pad_id, user_id=heir,
                                       role="owner"))
        else:
            await session.execute(
                update(PadMemberStore)
                .where(PadMemberStore.pad_id == pad_id,
                       PadMemberStore.user_id == heir)
                .values(role="owner"))

    # 2. Hard-delete personal pads and everything hanging off them.
    if plan["delete_pads"]:
        ids = plan["delete_pads"]
        report["embeddings_deleted"] = await _delete(
            session, PadEmbedding, PadEmbedding.pad_id.in_(ids))
        report["versions_deleted"] = await _delete(
            session, PadVersion, PadVersion.pad_id.in_(ids))
        report["attachment_chunks_deleted"] = await _delete(
            session, PadAttachmentChunkStore,
            PadAttachmentChunkStore.pad_id.in_(ids))
        await _delete(session, PadCommentStore,
                      PadCommentStore.pad_id.in_(ids))
        await _delete(session, ShareLinkStore,
                      ShareLinkStore.pad_id.in_(ids))
        await _delete(session, PadMemberStore,
                      PadMemberStore.pad_id.in_(ids))
        await _delete(session, PadStore, PadStore.id.in_(ids))

    # 3. Comments on surviving pads: re-root other people's replies,
    #    scrub mentions/resolution, then delete the user's own words.
    own_comments = (await session.execute(
        select(PadCommentStore.id)
        .where(PadCommentStore.author_id == user_id)
    )).scalars().all()
    if own_comments:
        await session.execute(
            update(PadCommentStore)
            .where(PadCommentStore.parent_id.in_(own_comments))
            .values(parent_id=None))
    report["comments_deleted"] = await _delete(
        session, PadCommentStore, PadCommentStore.author_id == user_id)
    await session.execute(
        update(PadCommentStore)
        .where(PadCommentStore.resolved_by == user_id)
        .values(resolved_by=None))
    mentioned = (await session.execute(
        select(PadCommentStore.id, PadCommentStore.mentioned_user_ids)
    )).all()
    for row in mentioned:
        ids = row.mentioned_user_ids or []
        if isinstance(ids, str):
            try:
                ids = json.loads(ids)
            except ValueError:
                ids = []
        if _same_id(user_id, ids):
            await session.execute(
                update(PadCommentStore)
                .where(PadCommentStore.id == row.id)
                .values(mentioned_user_ids=[
                    i for i in ids if not _same_id(user_id, [i])]))

    # 4. Remove the user from surviving pads' whitelists.
    pads_left = (await session.execute(
        select(PadStore.id, PadStore.whitelist)
    )).all()
    for row in pads_left:
        wl = row.whitelist or []
        if isinstance(wl, str):
            try:
                wl = json.loads(wl)
            except ValueError:
                wl = []
        if _same_id(user_id, wl):
            remaining = [i for i in wl if not _same_id(user_id, [i])]
            if session.bind is not None and session.bind.dialect.name == "sqlite":
                # ARRAY has no SQLite bind processor; loose test tables
                # store the whitelist as JSON text.
                await session.execute(
                    text("UPDATE pad_ws.pads SET whitelist = :wl "
                         "WHERE id = :id"),
                    {"wl": json.dumps([str(i) for i in remaining]),
                     "id": row.id.hex if isinstance(row.id, UUID) else row.id})
            else:
                await session.execute(
                    update(PadStore).where(PadStore.id == row.id).values(
                        whitelist=remaining))

    # 5. Personal rows everywhere.
    webhook_ids = (await session.execute(
        select(WebhookStore.id).where(WebhookStore.owner_id == user_id)
    )).scalars().all()
    if webhook_ids:
        await _delete(session, WebhookDeliveryStore,
                      WebhookDeliveryStore.webhook_id.in_(webhook_ids))
    for key, model, where in [
        ("webhooks_deleted", WebhookStore,
         WebhookStore.owner_id == user_id),
        ("api_tokens_deleted", ApiTokenStore,
         ApiTokenStore.user_id == user_id),
        ("agent_proposals_deleted", AgentWriteProposalStore,
         AgentWriteProposalStore.owner_id == user_id),
        ("mcp_keys_deleted", McpApiKey, McpApiKey.owner_id == user_id),
        ("notifications_deleted", NotificationStore,
         (NotificationStore.user_id == user_id)
         | (NotificationStore.actor_user_id == user_id)),
        ("notification_preferences_deleted", NotificationPreferenceStore,
         NotificationPreferenceStore.user_id == user_id),
        ("ai_conversations_deleted", AIConversation,
         AIConversation.owner_id == user_id),
        ("review_events_deleted", ReviewEventStore,
         ReviewEventStore.owner_id == user_id),
        ("flashcards_deleted", FlashcardStore,
         FlashcardStore.owner_id == user_id),
        ("idempotency_records_deleted", IdempotencyRecordStore,
         IdempotencyRecordStore.principal_id == user_id),
        ("folder_grants_deleted", FolderMemberStore,
         (FolderMemberStore.owner_id == user_id)
         | (FolderMemberStore.user_id == user_id)),
        ("share_links_deleted", ShareLinkStore,
         (ShareLinkStore.owner_id == user_id)
         | (ShareLinkStore.created_by == user_id)),
        ("pad_memberships_deleted", PadMemberStore,
         PadMemberStore.user_id == user_id),
        ("workspace_memberships_deleted", WorkspaceMemberStore,
         WorkspaceMemberStore.user_id == user_id),
        ("invitations_deleted", InvitationStore,
         (InvitationStore.created_by == user_id)
         | (InvitationStore.email == email)),
        ("invitation_requests_deleted", InvitationRequestStore,
         InvitationRequestStore.email == email),
        ("audit_events_deleted", AuditEventStore,
         AuditEventStore.actor_user_id == user_id),
        ("graph_pins_deleted", GraphPinStore,
         GraphPinStore.user_id == user_id),
        ("graph_theme_pins_deleted", GraphThemePinStore,
         GraphThemePinStore.user_id == user_id),
    ]:
        report[key] = await _delete(session, model, where)

    # 6. Solo workspaces, then the user row. A transferred pad can
    # still be homed in a solo workspace (shared with a non-member),
    # and so can a foreign pad: pads.workspace_id is NOT NULL
    # ON DELETE RESTRICT, so deleting the workspace first would fail
    # the whole erasure (#434). Re-home every stranded pad into its
    # (new) owner's default workspace, like the workspace-delete
    # endpoint does.
    if plan["delete_workspaces"]:
        stranded = (await session.execute(
            select(PadStore.id, PadStore.owner_id).where(
                PadStore.workspace_id.in_(plan["delete_workspaces"]))
        )).all()
        for pad_id, owner_id in stranded:
            owner = (await session.execute(
                select(UserStore).where(UserStore.id == owner_id)
            )).scalar_one()
            home = await ensure_default_workspace(session, owner)
            await session.execute(
                update(PadStore).where(PadStore.id == pad_id)
                .values(workspace_id=home.id))
        await _delete(session, WorkspaceStore,
                      WorkspaceStore.id.in_(plan["delete_workspaces"]))
    await _delete(session, UserStore, UserStore.id == user_id)

    # 7. Anonymised tombstone: proof without a person.
    session.add(AuditEventStore(
        actor_user_id=None, api_token_id=None,
        action="account.erased", resource_type="account",
        resource_id=None,
        event_metadata={k: v for k, v in report.items()
                        if isinstance(v, int)},
    ))
    await session.flush()
    return report
