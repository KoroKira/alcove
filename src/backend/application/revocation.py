"""Total revocation (collaboration lot 2, tranche 0).

Removing a workspace member, revoking a guest link and revoking an
agent must cut every channel in under five seconds, with the effect
announced before confirmation and a workspace journal entry.

What already existed and is reused, not reinvented: pad/folder grant
removal with audit + notification, guest-link revocation (404,
indistinguishable), agent revocation cascading to descendant mandates
and cancelling pending proposals with a chained journal.

What this module adds:
- a Redis pub/sub revocation bus: every gesture publishes after
  commit, open pad WebSockets re-check immediately and close when
  access is gone (the 30 s periodic check stays as a safety net);
- the total workspace-member cascade: pad grants and folder grants
  reaching into the workspace, guest links the member created there,
  workspace-bound credentials (with their descendant mandates) and
  pending proposals for the workspace. The member's own pads and
  unbound credentials are untouched — removal is not confiscation;
- the preview counts shown before confirmation, computed by the
  exact same collection the cascade then applies.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from application.principal import Principal
from database.models.agent_proposal_model import AgentWriteProposalStore
from database.models.api_token_model import ApiTokenStore
from database.models.mcp_api_key_model import McpApiKey
from database.models.pad_member_model import PadMemberStore
from database.models.pad_model import PadStore
from database.models.sharing_model import FolderMemberStore, ShareLinkStore

logger = logging.getLogger(__name__)

REVOCATION_CHANNEL = "revocation:events"


def revocation_event(kind: str, **ids: Optional[UUID]) -> dict[str, Any]:
    """Bus payload: ids only, never content or secrets."""
    return {
        "kind": kind,
        **{key: str(value) for key, value in ids.items() if value is not None},
    }


def event_affects(
    event: dict[str, Any], *, user_id: UUID, token_id: Optional[UUID],
) -> bool:
    """True when an open socket must re-check its access now.

    A user match re-checks (and keeps the socket when the pad is
    still readable, e.g. the member's own pad); a credential match
    re-checks the token. Guest-link events affect no authenticated
    socket: guests hold no WebSocket, their next HTTP request 404s.
    """
    if event.get("user_id") == str(user_id):
        return True
    return token_id is not None and event.get("credential_id") == str(token_id)


async def publish_revocation(event: dict[str, Any]) -> None:
    """Best-effort bus publish, after the caller's commit.

    The database state is the source of truth and the 30 s periodic
    WebSocket check remains: a lost publish delays the socket close,
    it never resurrects access (HTTP and mutation frames re-check
    against the database on every request).
    """
    try:
        from cache import RedisClient

        redis = await RedisClient.get_instance()
        await redis.publish(REVOCATION_CHANNEL, json.dumps(event))
    except Exception:
        logger.warning("Revocation publish failed for %s",
                       event.get("kind"), exc_info=True)


# ── Workspace member: collect, preview, cascade ─────────────────────


def _is_live(row: Any, now: datetime) -> bool:
    if getattr(row, "revoked_at", None) is not None:
        return False
    expires_at = getattr(row, "expires_at", None)
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= now:
            return False
    return True


async def _collect_workspace_member_access(
    session: AsyncSession, workspace_id: UUID, user_id: UUID,
) -> dict[str, Any]:
    """Everything the cascade will cut, collected once.

    Preview and removal share this collection so the announced
    effect is the applied effect. Bounded by the member's own
    grants/credentials, never by library size: every query is keyed
    on the user, the workspace, or a folder the member was granted.
    """
    now = datetime.now(timezone.utc)

    pad_grants = (await session.execute(
        select(PadMemberStore.id, PadMemberStore.pad_id)
        .join(PadStore, PadStore.id == PadMemberStore.pad_id)
        .where(
            PadMemberStore.user_id == user_id,
            PadMemberStore.role != "owner",
            PadStore.workspace_id == workspace_id,
            PadStore.owner_id != user_id,
            PadStore.deleted_at.is_(None),
        )
    )).all()

    folder_rows = (await session.execute(
        select(FolderMemberStore).where(
            FolderMemberStore.user_id == user_id,
            FolderMemberStore.owner_id != user_id,
        )
    )).scalars().all()
    folder_grants = []
    for row in folder_rows:
        reaches = (await session.execute(
            select(PadStore.id).where(
                PadStore.owner_id == row.owner_id,
                PadStore.folder == row.folder,
                PadStore.workspace_id == workspace_id,
                PadStore.deleted_at.is_(None),
            ).limit(1)
        )).scalar_one_or_none()
        if reaches is not None:
            folder_grants.append(row)

    link_rows = (await session.execute(
        select(ShareLinkStore).where(
            ShareLinkStore.created_by == user_id,
            ShareLinkStore.revoked_at.is_(None),
        )
    )).scalars().all()
    share_links = []
    for link in link_rows:
        if not _is_live(link, now):
            continue
        if link.pad_id is not None:
            pad_workspace = (await session.execute(
                select(PadStore.workspace_id).where(PadStore.id == link.pad_id)
            )).scalar_one_or_none()
            if pad_workspace == workspace_id:
                share_links.append(link)
        elif link.folder:
            reaches = (await session.execute(
                select(PadStore.id).where(
                    PadStore.owner_id == link.owner_id,
                    PadStore.folder == link.folder,
                    PadStore.workspace_id == workspace_id,
                    PadStore.deleted_at.is_(None),
                ).limit(1)
            )).scalar_one_or_none()
            if reaches is not None:
                share_links.append(link)

    credentials: list[tuple[str, Any]] = []
    for source, model, owner_column in (
        ("mcp", McpApiKey, McpApiKey.owner_id),
        ("api_token", ApiTokenStore, ApiTokenStore.user_id),
    ):
        rows = (await session.execute(
            select(model).where(
                owner_column == user_id,
                model.workspace_id == workspace_id,
                model.revoked_at.is_(None),
            )
        )).scalars().all()
        credentials.extend(
            (source, row) for row in rows if _is_live(row, now))

    from application.agent_delegation import descendants

    # A bound delegate is both a bound credential and a descendant
    # mandate: announce it once, as a descendant. Roots are the bound
    # credentials whose mandant is not itself being cut here.
    bound_ids = {row.id for _source, row in credentials}
    roots = [(source, row) for source, row in credentials
             if getattr(row, "delegated_from_id", None) not in bound_ids]
    descendant_rows = [(source, row) for source, row in credentials
                       if getattr(row, "delegated_from_id", None) in bound_ids]
    credential_ids = set(bound_ids)
    for source, row in roots:
        model = McpApiKey if source == "mcp" else ApiTokenStore
        for child in await descendants(session, model, row.id):
            if child.id not in credential_ids and _is_live(child, now):
                descendant_rows.append((source, child))
                credential_ids.add(child.id)
    credentials = roots

    proposals = (await session.execute(
        select(AgentWriteProposalStore).where(
            AgentWriteProposalStore.owner_id == user_id,
            AgentWriteProposalStore.status == "pending",
            AgentWriteProposalStore.workspace_id == workspace_id,
        )
    )).scalars().all()
    proposal_ids = {row.id for row in proposals}
    if credential_ids:
        extra = (await session.execute(
            select(AgentWriteProposalStore).where(
                AgentWriteProposalStore.status == "pending",
                AgentWriteProposalStore.credential_id.in_(credential_ids),
            )
        )).scalars().all()
        proposals.extend(row for row in extra if row.id not in proposal_ids)

    own_pads_kept = len((await session.execute(
        select(PadStore.id).where(
            PadStore.owner_id == user_id,
            PadStore.workspace_id == workspace_id,
            PadStore.deleted_at.is_(None),
        )
    )).all())

    return {
        "pad_grants": pad_grants,
        "folder_grants": folder_grants,
        "share_links": share_links,
        "credentials": credentials,
        "descendant_mandates": descendant_rows,
        "pending_proposals": proposals,
        "own_pads_kept": own_pads_kept,
    }


def _counts(collected: dict[str, Any]) -> dict[str, int]:
    return {
        "pad_grants": len(collected["pad_grants"]),
        "folder_grants": len(collected["folder_grants"]),
        "share_links": len(collected["share_links"]),
        "credentials": len(collected["credentials"]),
        "descendant_mandates": len(collected["descendant_mandates"]),
        "pending_proposals": len(collected["pending_proposals"]),
        "own_pads_kept": collected["own_pads_kept"],
    }


async def preview_workspace_member_revocation(
    session: AsyncSession, workspace_id: UUID, user_id: UUID,
) -> dict[str, int]:
    """Effect announced before confirmation: exact counts."""
    return _counts(await _collect_workspace_member_access(
        session, workspace_id, user_id))


async def revoke_workspace_member_access(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    actor: Principal,
) -> dict[str, int]:
    """Cut everything the preview announced. Caller commits, then
    publishes the bus event and writes the workspace journal entry
    with the returned counts."""
    from application.agent_approvals import cancel_proposals
    from application.agent_delegation import mandate_metadata
    from application.audit import record_audit

    collected = await _collect_workspace_member_access(
        session, workspace_id, user_id)
    now = datetime.now(timezone.utc)

    grant_ids = [row.id for row in collected["pad_grants"]]
    if grant_ids:
        await session.execute(delete(PadMemberStore).where(
            PadMemberStore.id.in_(grant_ids)))
        # Legacy whitelist mirror: a sole remaining whitelist entry
        # would resurrect editor access on an unmigrated pad.
        pad_ids = [row.pad_id for row in collected["pad_grants"]]
        pads = (await session.execute(
            select(PadStore.id, PadStore.whitelist).where(
                PadStore.id.in_(pad_ids))
        )).all()
        for pad_id, whitelist in pads:
            if whitelist and user_id in whitelist:
                await session.execute(
                    update(PadStore).where(PadStore.id == pad_id).values(
                        whitelist=[uid for uid in whitelist if uid != user_id],
                        updated_at=now,
                    ))

    if collected["folder_grants"]:
        await session.execute(delete(FolderMemberStore).where(
            FolderMemberStore.id.in_(
                [row.id for row in collected["folder_grants"]])))

    for link in collected["share_links"]:
        link.revoked_at = now

    all_credentials = collected["credentials"] + collected["descendant_mandates"]
    descendant_ids = {row.id for _source, row in collected["descendant_mandates"]}
    by_id = {row.id: row for _source, row in all_credentials}
    for source, row in all_credentials:
        row.revoked_at = now
        is_descendant = row.id in descendant_ids
        parent = by_id.get(getattr(row, "delegated_from_id", None))
        metadata: dict[str, Any] = {
            "tool": "mcp_key.revoked" if source == "mcp" else "api_token.revoked",
            "result": "success",
            "key_kind": "mcp" if source == "mcp" else "api",
            "workspace_id": str(workspace_id),
            "revoked_via": "cascade" if is_descendant
            else "workspace_member_removed",
        }
        if is_descendant and parent is not None:
            metadata.update(mandate_metadata(
                parent_public_id=str(
                    getattr(parent, "public_id", None) or parent.id),
                depth=int(row.delegation_depth or 0),
                scopes=row.scopes or [],
                expires_at=row.expires_at))
        await record_audit(
            session,
            Principal(id=user_id),
            action=metadata["tool"],
            resource_type="mcp_api_key" if source == "mcp" else "api_token",
            resource_id=row.id,
            metadata=metadata,
            mcp_api_key_id=row.id if source == "mcp" else None,
            api_token_id=row.id if source == "api_token" else None,
            chain=True,
        )

    if collected["pending_proposals"]:
        await cancel_proposals(
            session, collected["pending_proposals"],
            error_code="workspace_member_removed")

    await session.flush()
    return _counts(collected)
