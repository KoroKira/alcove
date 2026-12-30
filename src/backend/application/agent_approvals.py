"""Human approval queue for agent writes (issue #260).

A credential (MCP key / API token) with ``require_approval`` never
writes directly: each write call becomes a proposal row (exact
arguments + preview snapshot + expiry) and the agent is told it is
pending. A signed-in human approves or rejects in Settings; approval
claims the row first (so two approvers cannot replay twice), then the
caller-supplied executor replays the stored call exactly once. A
replay failure (e.g. the pad changed since the proposal, so the
optimistic lock refuses) lands as ``failed`` with the reason, never
as a silent partial write.

Every transition is audit-logged (``agent_proposal.*``) and a new
proposal queues an ``agent_approval`` notification for the owner.
Expiry is lazy (checked on list/decide/status) plus credential
revocation cancels that credential's pending proposals, so a revoked
key can never leave a live proposal behind.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Optional
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from application.audit import record_audit
from application.notifications import notify, publish
from application.principal import Principal
from database.models.agent_proposal_model import AgentWriteProposalStore

logger = logging.getLogger(__name__)

PROPOSAL_TTL = timedelta(days=7)
_PREVIEW_CHARS = 4000
_MAX_PENDING_PER_CREDENTIAL = 100

Executor = Callable[[AsyncSession, AgentWriteProposalStore], Awaitable[dict]]


class ProposalError(ValueError):
    """Decide/list refusal with a stable machine code for the UI."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _truncate(value: Any) -> tuple[str, bool]:
    text = value if isinstance(value, str) else json.dumps(
        value, ensure_ascii=False, indent=2, default=str)
    if len(text) > _PREVIEW_CHARS:
        return text[:_PREVIEW_CHARS], True
    return text, False


def build_preview(
    operation: str,
    arguments: dict,
    *,
    pad_name: Optional[str] = None,
) -> dict:
    """Human-readable snapshot of what approval would apply.

    ``before``/``after`` are display snippets only (truncated with a
    flag); replay always uses the stored arguments verbatim.
    """
    args = arguments or {}
    preview: dict[str, Any] = {"operation": operation}
    if pad_name:
        preview["pad_name"] = pad_name
    pad_id = args.get("pad_id") or args.get("destination_pad_id")
    if pad_id:
        preview["pad_id"] = str(pad_id)

    def put(key: str, value: Any) -> None:
        text, truncated = _truncate(value)
        preview[key] = text
        if truncated:
            preview[f"{key}_truncated"] = True

    if operation == "create_pad_from_template":
        preview["title"] = str(args.get("title") or args.get("template_id"))
        put("after", {"template_id": args.get("template_id"), "variables": args.get("variables", {})})
    elif operation in ("write_note", "create_pad"):
        preview["title"] = str(args.get("title") or args.get("display_name") or "")
        if args.get("content"):
            put("after", args["content"])
        elif args.get("data") is not None:
            put("after", args["data"])
    elif operation == "append_to_pad":
        put("after", args.get("content") or args.get("text") or "")
    elif operation == "edit_pad":
        edits = args.get("edits") or []
        put("before", "\n\n---\n\n".join(
            str(edit.get("old_text", "")) for edit in edits if isinstance(edit, dict)))
        put("after", "\n\n---\n\n".join(
            str(edit.get("new_text", "")) for edit in edits if isinstance(edit, dict)))
        preview["edit_count"] = len(edits)
    elif operation == "organize_pad":
        details = {k: args[k] for k in ("folder", "add_tags", "workspace_id")
                   if args.get(k) not in (None, [], "")}
        put("after", details)
    elif operation == "update_pad_content":
        put("after", args.get("data") or {})
    elif operation == "update_pad_metadata":
        put("after", args.get("changes") or {})
    elif operation == "batch_pads":
        ops = args.get("operations") or []
        preview["item_count"] = len(ops)
        preview["ops"] = sorted({str(o.get("op")) for o in ops if isinstance(o, dict)})
        put("after", {"pad_ids": [str(o.get("pad_id")) for o in ops if isinstance(o, dict)]})
    elif operation in ("rename_folder", "delete_folder"):
        preview["folder"] = str(args.get("folder") or "")
        if operation == "rename_folder":
            preview["new_name"] = str(args.get("new_name") or "")
    elif operation == "capture":
        preview["title"] = str(args.get("title") or args.get("url") or "")
        put("after", args.get("text") or args.get("url") or "")
    elif operation == "capture_triage":
        # #501: the capture inbox agent's suggestion for one capture.
        # ``folder``/``suggested_tags`` are shown for review; applying
        # (on approval) merges ``tags`` (already the full post-merge
        # list) into the pad, never the duplicate or the excerpt.
        preview["folder"] = args.get("folder")
        preview["suggested_tags"] = list(args.get("suggested_tags") or [])
        preview["duplicate"] = args.get("duplicate")
        preview["basis"] = args.get("basis")
        if args.get("excerpt"):
            put("excerpt", args["excerpt"])
    elif operation == "obsidian_push":
        put("after", args.get("content") or "")
    else:
        put("after", args)
    return preview


def _dedupe_hash(source: str, credential_id: Optional[UUID],
                 operation: str, arguments: dict) -> str:
    canonical = json.dumps(
        {"source": source, "credential_id": str(credential_id),
         "operation": operation, "arguments": arguments},
        ensure_ascii=False, sort_keys=True, default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def serialize(row: AgentWriteProposalStore) -> dict:
    """UI/agent view: preview + outcome, never the raw arguments."""
    return {
        "id": str(row.id),
        "source": row.source,
        "credential_name": row.credential_name,
        "operation": row.operation,
        "status": row.status,
        "preview": row.preview or {},
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "result": row.result,
        "error": row.error,
    }


async def _record_proposal_audit(
    session: AsyncSession, row: AgentWriteProposalStore, *, result: str,
    error_code: str | None = None,
) -> None:
    """Journal one proposal transition on the owning credential (#261).

    The event is hash-chained and carries only whitelisted journal
    metadata: operation, outcome, credential kind and pad id. Proposal
    arguments and preview content never enter the journal/export.
    """
    metadata = {
        "tool": row.operation,
        "result": result,
        "key_kind": {"mcp": "mcp", "api_token": "api"}.get(row.source, row.source),
    }
    raw_pad_id = (row.arguments or {}).get("pad_id")
    if raw_pad_id:
        try:
            metadata["pad_id"] = str(UUID(str(raw_pad_id)))
        except ValueError:
            pass
    if error_code:
        metadata["error_code"] = error_code[:80]
    # #501: a capture_agent-sourced proposal has no real api_tokens row,
    # so it must NOT be attributed via token_id (audit_events.api_token_id
    # is a foreign key to api_tokens; PostgreSQL rejects the insert).
    # Attribution rides in whitelisted metadata instead, and the journal
    # condition includes agent_write_proposal/capture_agent resources.
    if row.source == "capture_agent" and row.credential_id is not None:
        metadata["credential_id"] = str(row.credential_id)
    token_like = row.source == "api_token"
    await record_audit(
        session,
        Principal(
            id=row.owner_id,
            auth_type="api_token" if token_like else "session",
            token_id=row.credential_id if token_like else None,
        ),
        action="agent_proposal.created" if row.status == "pending" else f"agent_proposal.{row.status}",
        resource_type="agent_write_proposal",
        resource_id=row.id,
        metadata=metadata,
        mcp_api_key_id=row.credential_id if row.source == "mcp" else None,
        chain=True,
    )

async def create_proposal(
    session: AsyncSession,
    *,
    owner_id: UUID,
    source: str,
    credential_id: Optional[UUID],
    credential_name: str,
    operation: str,
    arguments: dict,
    workspace_id: Optional[UUID] = None,
    scopes: Optional[list] = None,
    pad_name: Optional[str] = None,
    now: Optional[datetime] = None,
) -> tuple[AgentWriteProposalStore, bool]:
    """Queue one write for human approval. Commits.

    Returns (row, created). An identical still-pending proposal from
    the same credential is returned with ``created=False`` so an agent
    retrying cannot stack duplicates in the queue.
    """
    now = now or datetime.now(timezone.utc)
    await expire_stale(session, owner_id=owner_id, now=now)
    digest = _dedupe_hash(source, credential_id, operation, arguments)
    existing = (await session.execute(
        select(AgentWriteProposalStore).where(
            AgentWriteProposalStore.dedupe_hash == digest,
            AgentWriteProposalStore.status == "pending",
        ).limit(1)
    )).scalar_one_or_none()
    if existing is not None:
        await session.commit()
        return existing, False

    pending = (await session.execute(
        select(AgentWriteProposalStore.id).where(
            AgentWriteProposalStore.source == source,
            AgentWriteProposalStore.credential_id == credential_id,
            AgentWriteProposalStore.status == "pending",
        ).limit(_MAX_PENDING_PER_CREDENTIAL + 1)
    )).scalars().all()
    if len(pending) >= _MAX_PENDING_PER_CREDENTIAL:
        await session.rollback()
        raise ProposalError(
            "queue_full",
            "Too many pending proposals for this credential; "
            "a human must review the queue before more writes.",
        )

    row = AgentWriteProposalStore(
        owner_id=owner_id,
        source=source,
        credential_id=credential_id,
        credential_name=credential_name or "",
        operation=operation,
        arguments=arguments,
        workspace_id=workspace_id,
        scopes=list(scopes or []),
        preview=build_preview(operation, arguments, pad_name=pad_name),
        dedupe_hash=digest,
        status="pending",
        expires_at=now + PROPOSAL_TTL,
    )
    session.add(row)
    await session.flush()
    await _record_proposal_audit(session, row, result="success")
    notification = await notify(
        session,
        user_id=owner_id,
        type_="agent_approval",
        actor_user_id=owner_id,
        actor_type="agent",
        payload={
            "proposal_id": str(row.id),
            "operation": operation,
            "key_name": credential_name,
            "key_kind": source,
            "pad_name": pad_name or (row.preview or {}).get("title") or "",
        },
    )
    await session.commit()
    await session.refresh(row)
    await publish(notification)
    return row, True


async def expire_stale(
    session: AsyncSession,
    *,
    owner_id: Optional[UUID] = None,
    now: Optional[datetime] = None,
) -> int:
    """Flip overdue pending proposals to ``expired`` (audited).

    Does not commit: the caller owns the transaction, except that
    list/decide paths commit right after.
    """
    now = now or datetime.now(timezone.utc)
    stmt = select(AgentWriteProposalStore).where(
        AgentWriteProposalStore.status == "pending",
        AgentWriteProposalStore.expires_at <= now,
    )
    if owner_id is not None:
        stmt = stmt.where(AgentWriteProposalStore.owner_id == owner_id)
    rows = (await session.execute(stmt.limit(500))).scalars().all()
    for row in rows:
        row.status = "expired"
        row.decided_at = now
        await _record_proposal_audit(
            session, row, result="denied", error_code="proposal_expired")
    if rows:
        await session.flush()
    return len(rows)


async def cancel_proposals(
    session: AsyncSession,
    rows: list[AgentWriteProposalStore],
    *,
    error_code: str = "credential_revoked",
) -> int:
    """Cancel pending proposals (audited, chained). No commit."""
    now = datetime.now(timezone.utc)
    cancelled = 0
    for row in rows:
        if row.status != "pending":
            continue
        row.status = "cancelled"
        row.decided_at = now
        row.error = error_code
        await _record_proposal_audit(
            session, row, result="denied", error_code=error_code)
        cancelled += 1
    if cancelled:
        await session.flush()
    return cancelled


async def cancel_for_credential(
    session: AsyncSession, *, source: str, credential_id: UUID,
) -> int:
    """Cancel a revoked credential's pending proposals. No commit."""
    rows = (await session.execute(
        select(AgentWriteProposalStore).where(
            AgentWriteProposalStore.source == source,
            AgentWriteProposalStore.credential_id == credential_id,
            AgentWriteProposalStore.status == "pending",
        )
    )).scalars().all()
    return await cancel_proposals(session, list(rows))


async def list_proposals(
    session: AsyncSession,
    *,
    owner_id: UUID,
    status: Optional[str] = None,
    limit: int = 100,
) -> list[AgentWriteProposalStore]:
    await expire_stale(session, owner_id=owner_id)
    await session.commit()
    stmt = select(AgentWriteProposalStore).where(
        AgentWriteProposalStore.owner_id == owner_id)
    if status:
        stmt = stmt.where(AgentWriteProposalStore.status == status)
    stmt = stmt.order_by(
        AgentWriteProposalStore.created_at.desc()).limit(max(1, min(limit, 200)))
    return list((await session.execute(stmt)).scalars().all())


async def pending_count(session: AsyncSession, *, owner_id: UUID) -> int:
    await expire_stale(session, owner_id=owner_id)
    await session.commit()
    rows = (await session.execute(
        select(AgentWriteProposalStore.id).where(
            AgentWriteProposalStore.owner_id == owner_id,
            AgentWriteProposalStore.status == "pending",
        ).limit(1000)
    )).scalars().all()
    return len(rows)


async def _claim(
    session: AsyncSession,
    *,
    owner_id: UUID,
    proposal_id: UUID,
    new_status: str,
) -> AgentWriteProposalStore:
    """Atomically move a pending proposal to ``new_status``.

    The conditional UPDATE is the claim: of two concurrent deciders
    exactly one sees rowcount 1, so approval replays at most once.
    Commits on success.
    """
    await expire_stale(session, owner_id=owner_id)
    now = datetime.now(timezone.utc)
    result = await session.execute(
        update(AgentWriteProposalStore)
        .where(
            AgentWriteProposalStore.id == proposal_id,
            AgentWriteProposalStore.owner_id == owner_id,
            AgentWriteProposalStore.status == "pending",
        )
        .values(status=new_status, decided_at=now, decided_by_id=owner_id)
    )
    if result.rowcount != 1:
        await session.rollback()
        row = (await session.execute(
            select(AgentWriteProposalStore).where(
                AgentWriteProposalStore.id == proposal_id,
                AgentWriteProposalStore.owner_id == owner_id,
            )
        )).scalar_one_or_none()
        if row is None:
            raise ProposalError("not_found", "Proposal not found.")
        raise ProposalError(
            "already_decided",
            f"Proposal is already {row.status}; it cannot be decided again.",
        )
    row = (await session.execute(
        select(AgentWriteProposalStore).where(
            AgentWriteProposalStore.id == proposal_id)
    )).scalar_one()
    await _record_proposal_audit(
        session, row,
        result="success" if new_status == "approved" else "denied",
        error_code=None if new_status == "approved" else "proposal_rejected")
    await session.commit()
    await session.refresh(row)
    return row


async def reject_proposal(
    session: AsyncSession, *, owner_id: UUID, proposal_id: UUID,
) -> AgentWriteProposalStore:
    return await _claim(
        session, owner_id=owner_id, proposal_id=proposal_id,
        new_status="rejected")


async def approve_proposal(
    session: AsyncSession,
    *,
    owner_id: UUID,
    proposal_id: UUID,
    executor: Executor,
) -> AgentWriteProposalStore:
    """Claim, replay exactly once via ``executor``, record outcome.

    Executor failures do not raise to the decider: the proposal lands
    as ``failed`` with the reason (audited), because the human did
    approve and the agent/human both need the trace.
    """
    row = await _claim(
        session, owner_id=owner_id, proposal_id=proposal_id,
        new_status="approved")
    try:
        result = await executor(session, row)
    except Exception as error:  # replay refusal (conflict, access, ...)
        await session.rollback()
        message = str(getattr(error, "message", None) or error)[:1000]
        row = (await session.execute(
            select(AgentWriteProposalStore).where(
                AgentWriteProposalStore.id == proposal_id)
        )).scalar_one()
        row.status = "failed"
        row.error = message
        await _record_proposal_audit(
            session, row, result="error", error_code="proposal_replay_failed")
        await session.commit()
        await session.refresh(row)
        logger.info("Agent proposal %s replay failed: %s", row.id, message)
        return row
    row = (await session.execute(
        select(AgentWriteProposalStore).where(
            AgentWriteProposalStore.id == proposal_id)
    )).scalar_one()
    row.result = _result_summary(result)
    await session.commit()
    await session.refresh(row)
    return row


def _result_summary(result: Any) -> dict:
    """Keep ids/urls/status flags from a replay result, drop content."""
    if not isinstance(result, dict):
        return {"ok": True}
    summary: dict[str, Any] = {}
    for key in ("id", "pad_id", "url", "title", "display_name", "status",
                "changed", "fetched", "updated_at"):
        value = result.get(key)
        if isinstance(value, (str, bool, int)):
            summary[key] = value
    pad = result.get("pad")
    if isinstance(pad, dict):
        for key in ("id", "display_name", "url"):
            if isinstance(pad.get(key), str):
                summary.setdefault(key, pad[key])
    return summary or {"ok": True}
