"""Capture inbox (#501): triage queue for every capture surface.

A capture (browser extension, PWA share target, ``capture:write`` API
token -- all through :mod:`application.capture`) lands with
``inbox_captured=true`` on the pad and nothing else happens: the pad
is immediately usable like any other, it just also shows up in the
owner's inbox until triaged.

Right after a capture is created, :func:`generate_proposal_for_capture`
tries once, bounded and governed, to suggest a folder/tags/duplicate/
excerpt for it. "Governed" reuses the exact machinery issue #260/#262
already built for MCP keys: a suggestion is a ``capture_agent``-sourced
row in the shared :mod:`application.agent_approvals` queue, charged
against a per-owner :class:`CaptureAgentStore` row through
:mod:`services.key_budgets`, and stopped the same way an MCP key is
(``revoked_at`` + :func:`application.agent_approvals.cancel_for_credential`).
Nothing here ever writes, merges or deletes a pad -- the owner's
approval (bulk or one by one) is what applies a suggestion, through
the same ``agent_write_proposals`` replay path every other proposal
uses.

Generation never raises into the caller: a capture must succeed
whether or not a suggestion could be made (no budget, agent stopped,
no embeddings yet, any bug) -- the item simply stays in the inbox
with no proposal, shown as "agent unavailable" rather than a made-up
summary.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from application.agent_approvals import (
    ProposalError,
    approve_proposal,
    cancel_for_credential,
    create_proposal,
    reject_proposal,
    serialize,
)
from application.audit import record_audit
from application.errors import ValidationError
from application.principal import Principal
from database.models.agent_proposal_model import AgentWriteProposalStore
from database.models.capture_agent_model import CaptureAgentStore
from database.models.pad_model import PadStore
from services.key_budgets import BudgetExceeded, charge, usage_snapshot
from services.pad_centroids import centroids_for_pads, load_owner_pads
from services.provenance import canonical_url
from services.similarity import DUPLICATE_THRESHOLD, normalize_title

logger = logging.getLogger(__name__)

# Caps: one inbox page is never the whole library, one bulk gesture
# never touches an unbounded number of pads, and the agent itself
# never generates without limit even before any owner-set ceiling.
MAX_PAGE_LIMIT = 50
DEFAULT_PAGE_LIMIT = 20
MAX_BULK_ITEMS = 50
DEFAULT_DAILY_PROPOSAL_LIMIT = 200
EXCERPT_CHARS = 220

_AGENT_CREDENTIAL_NAME = "Agent de tri (boîte de réception)"


def _excerpt(preview_prefix: Optional[str]) -> str:
    """Deterministic local excerpt -- never an invented/agent summary.

    Reuses the pad's already-materialized ``preview_prefix`` (trigger-
    maintained, see ``database/models/pad_model.py``): no extra scan,
    no LLM call. Cut at a word boundary so it never ends mid-word.
    """
    text = (preview_prefix or "").strip()
    if len(text) <= EXCERPT_CHARS:
        return text
    cut = text[:EXCERPT_CHARS]
    last_space = cut.rfind(" ")
    if last_space > EXCERPT_CHARS // 2:
        cut = cut[:last_space]
    return cut.rstrip() + "…"


def _duplicate_candidate(
    *,
    pad_id: str,
    title: str,
    source_url: Optional[str],
    pads: list,
    centroids: dict[str, list[float]],
    query_vector: Optional[list[float]],
) -> Optional[dict]:
    """Best single duplicate match for one candidate against a bounded
    window of the owner's other pads, cheapest/most certain signal
    first. Informational only -- nothing here merges or deletes.
    """
    if source_url:
        canon = canonical_url(source_url)
        for pad in pads:
            if pad.id != pad_id and pad.source_url and canonical_url(pad.source_url) == canon:
                return {"pad_id": pad.id, "title": pad.title, "reason": "same_source", "score": None}
    norm = normalize_title(title)
    if norm:
        for pad in pads:
            if pad.id != pad_id and normalize_title(pad.title) == norm:
                return {"pad_id": pad.id, "title": pad.title, "reason": "same_title", "score": None}
    if query_vector:
        from services.ingest_suggestions import semantic_neighbours

        neighbours = semantic_neighbours(
            [p for p in pads if p.id != pad_id], centroids, query_vector,
            threshold=DUPLICATE_THRESHOLD,
        )
        if neighbours:
            best = neighbours[0]
            return {
                "pad_id": best["pad"].id, "title": best["pad"].title,
                "reason": "near_duplicate", "score": best["score"],
            }
    return None


async def _get_or_create_agent(session: AsyncSession, owner_id: UUID) -> CaptureAgentStore:
    row = (await session.execute(
        select(CaptureAgentStore).where(CaptureAgentStore.owner_id == owner_id)
    )).scalar_one_or_none()
    if row is not None:
        return row
    row = CaptureAgentStore(
        owner_id=owner_id, daily_call_limit=DEFAULT_DAILY_PROPOSAL_LIMIT,
    )
    session.add(row)
    try:
        await session.commit()
    except Exception:
        # Lost a create race with a concurrent capture for the same
        # owner (unique owner_id): the other row already exists.
        await session.rollback()
        row = (await session.execute(
            select(CaptureAgentStore).where(CaptureAgentStore.owner_id == owner_id)
        )).scalar_one()
    return row


async def agent_status(session: AsyncSession, owner_id: UUID) -> dict:
    """The owner's governance view: enabled/stopped + today's usage."""
    row = (await session.execute(
        select(CaptureAgentStore).where(CaptureAgentStore.owner_id == owner_id)
    )).scalar_one_or_none()
    if row is None:
        return {
            "enabled": True, "revoked_at": None,
            "usage": {"daily_call_limit": DEFAULT_DAILY_PROPOSAL_LIMIT, "calls_today": 0},
        }
    return {
        "enabled": row.revoked_at is None,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
        "usage": usage_snapshot(row),
    }


async def set_agent_enabled(session: AsyncSession, principal: Principal, enabled: bool) -> dict:
    """The owner's stop/resume gesture (#501). Audited, chained."""
    agent = await _get_or_create_agent(session, principal.id)
    now = datetime.now(timezone.utc)
    if enabled and agent.revoked_at is not None:
        agent.revoked_at = None
        action = "capture_agent.enabled"
    elif not enabled and agent.revoked_at is None:
        agent.revoked_at = now
        action = "capture_agent.revoked"
    else:
        await session.commit()
        return await agent_status(session, principal.id)
    cancelled = 0
    if not enabled:
        cancelled = await cancel_for_credential(
            session, source="capture_agent", credential_id=agent.id)
    await record_audit(
        session, principal, action=action, resource_type="capture_agent",
        resource_id=agent.id,
        metadata={"tool": action, "result": "success", "key_kind": "capture_agent",
                  "cascade_count": cancelled},
        chain=True,
    )
    await session.commit()
    return await agent_status(session, principal.id)


async def generate_proposal_for_capture(
    session: AsyncSession, principal: Principal, pad_id: UUID,
) -> Optional[AgentWriteProposalStore]:
    """Best-effort, bounded, governed suggestion for one fresh capture.

    Never raises: any failure (budget, revoked, missing embeddings,
    unexpected error) leaves the pad in the inbox with no proposal
    rather than breaking the capture that is already committed.
    """
    try:
        agent = await _get_or_create_agent(session, principal.id)
        if agent.revoked_at is not None:
            await session.commit()
            return None
        try:
            await charge(session, CaptureAgentStore, agent.id, calls=1)
        except (BudgetExceeded, KeyError):
            await session.rollback()
            return None

        pad_row = (await session.execute(
            select(PadStore).where(PadStore.id == pad_id)
        )).scalar_one_or_none()
        if pad_row is None or pad_row.pad_type != "document":
            await session.commit()
            return None

        content = ""
        if isinstance(pad_row.data, dict):
            content = str(pad_row.data.get("content") or "")

        pads, _fingerprint = await load_owner_pads(
            session, principal.id, workspace_id=pad_row.workspace_id)
        pads = [p for p in pads if p.id != str(pad_id)]
        centroids = await centroids_for_pads(
            session, [UUID(p.id) for p in pads] + [pad_id])
        query_vector = centroids.get(str(pad_id))

        from services.ingest_suggestions import build_suggestions

        suggestions = build_suggestions(
            pads, centroids, pad_row.display_name, content, query_vector)

        folder = None
        if not pad_row.folder and suggestions.get("folder"):
            folder = suggestions["folder"]["folder"]
        current_tags = list(pad_row.tags or [])
        suggested_tags = [
            item["tag"] for item in (suggestions.get("tags") or [])
            if item["tag"] not in current_tags
        ]
        merged_tags = (current_tags + suggested_tags)[:20] if suggested_tags else None

        duplicate = _duplicate_candidate(
            pad_id=str(pad_id), title=pad_row.display_name,
            source_url=pad_row.source_url, pads=pads, centroids=centroids,
            query_vector=query_vector,
        )

        arguments = {
            "pad_id": str(pad_id),
            "folder": folder,
            "tags": merged_tags,
            "suggested_tags": suggested_tags,
            "duplicate": duplicate,
            "excerpt": _excerpt(pad_row.preview_prefix),
            "basis": suggestions.get("basis"),
            "expected_updated_at": (
                pad_row.updated_at.isoformat() if pad_row.updated_at else None),
        }
        row, _created = await create_proposal(
            session, owner_id=principal.id, source="capture_agent",
            credential_id=agent.id, credential_name=_AGENT_CREDENTIAL_NAME,
            operation="capture_triage", arguments=arguments,
            workspace_id=pad_row.workspace_id, scopes=["pads:write"],
            pad_name=pad_row.display_name,
        )
        # Preserve updated_at: the proposal's CAS token is the pad's
        # updated_at at generation time; bumping it here (column
        # onupdate) would make every approval fail as "modified".
        await session.execute(
            update(PadStore).where(PadStore.id == pad_id)
            .values(inbox_proposal_id=row.id, updated_at=pad_row.updated_at))
        await session.commit()
        return row
    except ProposalError:
        await session.rollback()
        return None
    except Exception:
        logger.exception("Capture inbox proposal generation failed for pad %s", pad_id)
        await session.rollback()
        return None


def _encode_cursor(created_at: datetime, pad_id: UUID) -> str:
    import base64
    import json

    payload = json.dumps([created_at.isoformat(), str(pad_id)], separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    import base64
    import json

    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        raw = json.loads(base64.urlsafe_b64decode(padded.encode()))
        return datetime.fromisoformat(raw[0]), UUID(raw[1])
    except Exception as error:
        raise ValidationError("Invalid inbox page cursor") from error


def _source_label(pad: PadStore) -> str:
    """Honest, not over-specific: the API has no field distinguishing
    the extension from a bare ``capture:write`` API call, so both
    read as ``capture``; a real content type (``web``, ``youtube``,
    ``pdf``...) means a URL was captured and classified by the
    ingest pipeline."""
    source_type = pad.source_type or ""
    if source_type == "share-target":
        return "share-target"
    if source_type == "capture":
        return "capture"
    if source_type:
        return source_type
    return "capture"


async def list_inbox(
    session: AsyncSession, principal: Principal, *,
    cursor: Optional[str] = None, limit: int = DEFAULT_PAGE_LIMIT,
) -> dict:
    """One bounded, keyset-paginated page of the owner's pending inbox.

    Strictly ``owner_id == principal.id`` -- never the broader
    "readable" boundary other pad listings use, so a shared/member pad
    can never surface in someone else's inbox and a stranger's query
    (different owner_id) always returns an empty page.
    """
    limit = max(1, min(int(limit), MAX_PAGE_LIMIT))
    conditions = [
        PadStore.owner_id == principal.id,
        PadStore.inbox_captured.is_(True),
        PadStore.inbox_triaged_at.is_(None),
        PadStore.deleted_at.is_(None),
    ]
    if cursor:
        after_created, after_id = _decode_cursor(cursor)
        conditions.append(
            tuple_(PadStore.created_at, PadStore.id) < tuple_(after_created, after_id))
    stmt = (
        select(
            PadStore.id, PadStore.display_name, PadStore.folder, PadStore.tags,
            PadStore.source_url, PadStore.source_type, PadStore.created_at,
            PadStore.inbox_proposal_id, PadStore.thumbnail_url,
        )
        .where(*conditions)
        .order_by(PadStore.created_at.desc(), PadStore.id.desc())
        .limit(limit + 1)
    )
    rows = (await session.execute(stmt)).all()
    has_more = len(rows) > limit
    rows = rows[:limit]

    proposal_ids = [row.inbox_proposal_id for row in rows if row.inbox_proposal_id]
    proposals_by_id: dict[UUID, AgentWriteProposalStore] = {}
    if proposal_ids:
        proposal_rows = (await session.execute(
            select(AgentWriteProposalStore).where(
                AgentWriteProposalStore.id.in_(proposal_ids),
                AgentWriteProposalStore.owner_id == principal.id,
            )
        )).scalars().all()
        proposals_by_id = {row.id: row for row in proposal_rows}

    items = []
    for row in rows:
        proposal = proposals_by_id.get(row.inbox_proposal_id) if row.inbox_proposal_id else None
        items.append({
            "pad_id": str(row.id),
            "display_name": row.display_name,
            "folder": row.folder,
            "tags": list(row.tags or []),
            "source_url": row.source_url,
            "source": _source_label(row),
            "thumbnail_url": row.thumbnail_url,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "proposal": serialize(proposal) if proposal is not None else None,
        })
    next_cursor = None
    if has_more and rows:
        next_cursor = _encode_cursor(rows[-1].created_at, rows[-1].id)
    return {"items": items, "next_cursor": next_cursor, "has_more": has_more}


async def _stamp_triaged(session: AsyncSession, pad_id: UUID, owner_id: UUID) -> None:
    await session.execute(
        update(PadStore).where(
            PadStore.id == pad_id, PadStore.owner_id == owner_id,
        ).values(inbox_triaged_at=datetime.now(timezone.utc),
                 updated_at=PadStore.updated_at))
    await session.commit()


async def resolve_inbox_items(
    session: AsyncSession, principal: Principal, *,
    pad_ids: list[UUID], action: str,
) -> list[dict]:
    """Bulk validate ("approve") or reject/ignore a bounded selection.

    One honest result per pad id, never all-or-nothing: an item with
    no proposal (agent unavailable/revoked at capture time) is simply
    dismissed from the inbox; an item whose proposal fails to replay
    (e.g. the pad changed since) is reported ``failed`` and stays in
    the inbox so the owner notices. Duplicate flags are never applied
    here -- only ``capture_triage``'s folder/tags, same as a single
    approval would.
    """
    if action not in ("approve", "reject"):
        raise ValidationError("action must be 'approve' or 'reject'")
    pad_ids = list(dict.fromkeys(pad_ids))[:MAX_BULK_ITEMS]
    if not pad_ids:
        return []

    pad_rows = (await session.execute(
        select(PadStore.id, PadStore.inbox_proposal_id).where(
            PadStore.id.in_(pad_ids),
            PadStore.owner_id == principal.id,
            PadStore.inbox_captured.is_(True),
            PadStore.inbox_triaged_at.is_(None),
        )
    )).all()
    by_pad_id = {row.id: row.inbox_proposal_id for row in pad_rows}

    from routers.agent_approvals_router import _executor

    results = []
    for pad_id in pad_ids:
        if pad_id not in by_pad_id:
            results.append({"pad_id": str(pad_id), "status": "not_found"})
            continue
        proposal_id = by_pad_id[pad_id]
        if proposal_id is None:
            await _stamp_triaged(session, pad_id, principal.id)
            results.append({"pad_id": str(pad_id), "status": "dismissed_no_proposal"})
            continue
        try:
            if action == "approve":
                row = await approve_proposal(
                    session, owner_id=principal.id, proposal_id=proposal_id,
                    executor=_executor)
            else:
                row = await reject_proposal(
                    session, owner_id=principal.id, proposal_id=proposal_id)
        except ProposalError as error:
            results.append({
                "pad_id": str(pad_id), "status": "error", "error": str(error),
            })
            continue
        if row.status == "failed":
            results.append({
                "pad_id": str(pad_id), "status": "failed", "error": row.error,
            })
            continue
        await _stamp_triaged(session, pad_id, principal.id)
        results.append({
            "pad_id": str(pad_id), "status": row.status,
            "proposal": serialize(row),
        })
    return results


async def dismiss_items(
    session: AsyncSession, principal: Principal, *, pad_ids: list[UUID],
) -> list[dict]:
    """Remove items from the inbox without applying anything.

    Separate from :func:`resolve_inbox_items` (which always goes
    through reject when a proposal exists): this is the plain "I've
    seen it, leave it as it is" gesture, audited per pad.
    """
    pad_ids = list(dict.fromkeys(pad_ids))[:MAX_BULK_ITEMS]
    if not pad_ids:
        return []
    pad_rows = (await session.execute(
        select(PadStore.id).where(
            PadStore.id.in_(pad_ids),
            PadStore.owner_id == principal.id,
            PadStore.inbox_captured.is_(True),
            PadStore.inbox_triaged_at.is_(None),
        )
    )).scalars().all()
    found = set(pad_rows)
    results = []
    for pad_id in pad_ids:
        if pad_id not in found:
            results.append({"pad_id": str(pad_id), "status": "not_found"})
            continue
        await record_audit(
            session, principal, action="inbox.dismissed", resource_type="pad",
            resource_id=pad_id,
            metadata={"tool": "inbox.dismissed", "result": "success", "pad_id": str(pad_id)},
            chain=True,
        )
        await _stamp_triaged(session, pad_id, principal.id)
        results.append({"pad_id": str(pad_id), "status": "dismissed"})
    return results
