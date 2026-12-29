"""Agent journal (#261): per-key activity, export, tamper-evident chain.

The journal reuses the append-only ``audit_events`` table. Every event
attributable to an agent credential (MCP key or API token) is visible to
the credential owner in Settings, filterable and exportable as JSON/CSV.

Privacy contract: entries carry only the tool/action name, the pad id,
the timestamp, the result and, when a version snapshot exists, a diff
link. Never tool arguments, pad content, prompts or secrets. Metadata
written by journal producers is whitelisted here, and serialization
whitelists again, so a future producer cannot leak content by accident.

Tamper evidence: journal events recorded through :func:`record_agent_event`
(or ``record_audit(..., chain=True)``) form a per-owner SHA-256 hash
chain (``prev_hash`` -> ``event_hash`` over the canonical event fields).
Editing or deleting a chained row breaks every later link, which the
export exposes so the owner can verify offline. This is tamper-evidence,
not a signature: an attacker with full DB write access could recompute
the whole chain, which is why exports are meant to be kept off-instance.
"""

import csv
import hashlib
import io
import json
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID, uuid4

from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.api_token_model import ApiTokenStore
from database.models.audit_event_model import AuditEventStore
from database.models.mcp_api_key_model import McpApiKey
from database.models.pad_model import PadStore

# Only these metadata keys may ever reach the journal/export.
SAFE_METADATA_KEYS = frozenset({
    "tool", "result", "pad_id", "version_id", "error_code",
    "key_kind", "budget", "used", "limit", "route",
    # #275 delegation mandate link: ids, depth, scopes and expiry of
    # the delegate, never secret material or arguments.
    "parent_key_id", "delegate_key_id", "delegation_depth",
    "delegate_scopes", "delegate_expires_at", "revoked_via",
    "cascade_count", "credential_id",
})

RESULTS = frozenset({"success", "error", "denied"})

# Lifecycle actions recorded by a browser session about a credential.
_LIFECYCLE_RESOURCE_TYPES = ("mcp_api_key", "api_token", "capture_agent", "agent_write_proposal")


def sanitize_metadata(metadata: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Whitelist + scalar-only view of event metadata."""
    clean: dict[str, Any] = {}
    for key, value in (metadata or {}).items():
        if key not in SAFE_METADATA_KEYS:
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            clean[key] = value
    return clean


def compute_event_hash(
    *,
    prev_hash: Optional[str],
    event_id: UUID,
    created_at: datetime,
    actor_user_id: Optional[UUID],
    api_token_id: Optional[UUID],
    mcp_api_key_id: Optional[UUID],
    action: str,
    resource_type: str,
    resource_id: Optional[UUID],
    metadata: dict[str, Any],
) -> str:
    canonical = json.dumps(
        {
            "prev": prev_hash or "",
            "id": str(event_id),
            "at": created_at.astimezone(timezone.utc).isoformat(),
            "actor": str(actor_user_id) if actor_user_id else None,
            "api_token": str(api_token_id) if api_token_id else None,
            "mcp_key": str(mcp_api_key_id) if mcp_api_key_id else None,
            "action": action,
            "resource_type": resource_type,
            "resource_id": str(resource_id) if resource_id else None,
            "metadata": sanitize_metadata(metadata),
        },
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def chain_event(session: AsyncSession, event: AuditEventStore) -> AuditEventStore:
    """Attach ``event`` to its owner's hash chain (not yet committed).

    A transaction-scoped advisory lock serializes chained inserts per
    owner on PostgreSQL so concurrent tool calls cannot fork the chain.
    """
    if event.id is None:
        event.id = uuid4()
    if event.created_at is None:
        event.created_at = datetime.now(timezone.utc)
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": f"agent-journal:{event.actor_user_id}"},
        )
    prev_hash = (await session.execute(
        select(AuditEventStore.event_hash)
        .where(
            AuditEventStore.actor_user_id == event.actor_user_id,
            AuditEventStore.event_hash.is_not(None),
        )
        .order_by(AuditEventStore.created_at.desc(), AuditEventStore.id.desc())
        .limit(1)
    )).scalar_one_or_none()
    event.prev_hash = prev_hash
    event.event_hash = compute_event_hash(
        prev_hash=prev_hash,
        event_id=event.id,
        created_at=event.created_at,
        actor_user_id=event.actor_user_id,
        api_token_id=event.api_token_id,
        mcp_api_key_id=event.mcp_api_key_id,
        action=event.action,
        resource_type=event.resource_type,
        resource_id=event.resource_id,
        metadata=event.event_metadata or {},
    )
    return event


async def record_agent_event(
    session: AsyncSession,
    *,
    owner_id: UUID,
    key_kind: str,  # "mcp" | "api"
    key_row_id: UUID,
    tool: str,
    result: str,
    pad_id: Optional[UUID] = None,
    version_id: Optional[UUID] = None,
    error_code: Optional[str] = None,
) -> AuditEventStore:
    """Record one agent action, chained. Caller commits."""
    metadata: dict[str, Any] = {
        "tool": tool[:80],
        "result": result if result in RESULTS else "error",
        "key_kind": key_kind,
    }
    if pad_id is not None:
        metadata["pad_id"] = str(pad_id)
    if version_id is not None:
        metadata["version_id"] = str(version_id)
    if error_code:
        metadata["error_code"] = str(error_code)[:80]
    event = AuditEventStore(
        actor_user_id=owner_id,
        api_token_id=key_row_id if key_kind == "api" else None,
        mcp_api_key_id=key_row_id if key_kind == "mcp" else None,
        action="agent.tool_call",
        resource_type="pad" if pad_id is not None else (
            "mcp_api_key" if key_kind == "mcp" else "api_token"),
        resource_id=pad_id if pad_id is not None else key_row_id,
        event_metadata=metadata,
    )
    await chain_event(session, event)
    session.add(event)
    return event


def _journal_condition(owner_id: UUID):
    return (
        AuditEventStore.actor_user_id == owner_id,
        or_(
            AuditEventStore.mcp_api_key_id.is_not(None),
            AuditEventStore.api_token_id.is_not(None),
            AuditEventStore.resource_type.in_(_LIFECYCLE_RESOURCE_TYPES),
        ),
    )


async def list_owner_keys(session: AsyncSession, owner_id: UUID) -> list[dict[str, Any]]:
    """Filter options: every credential the owner ever had (incl. revoked)."""
    keys: list[dict[str, Any]] = []
    mcp_rows = (await session.execute(
        select(McpApiKey).where(McpApiKey.owner_id == owner_id)
        .order_by(McpApiKey.created_at.desc()).limit(100)
    )).scalars().all()
    for row in mcp_rows:
        keys.append({
            "kind": "mcp", "id": row.public_id,
            "name": row.name or "Connexion MCP",
            "revoked": row.revoked_at is not None,
        })
    api_rows = (await session.execute(
        select(ApiTokenStore).where(ApiTokenStore.user_id == owner_id)
        .order_by(ApiTokenStore.created_at.desc()).limit(100)
    )).scalars().all()
    for row in api_rows:
        keys.append({
            "kind": "api", "id": str(row.id), "name": row.name,
            "revoked": row.revoked_at is not None,
        })
    return keys


async def _resolve_key_filter(
    session: AsyncSession, owner_id: UUID, key_kind: str, key_id: str,
) -> Optional[UUID]:
    """Map the public filter value to the credential row id, owner-scoped."""
    if key_kind == "mcp":
        return (await session.execute(
            select(McpApiKey.id).where(
                McpApiKey.owner_id == owner_id, McpApiKey.public_id == key_id)
        )).scalar_one_or_none()
    if key_kind == "api":
        try:
            token_id = UUID(key_id)
        except ValueError:
            return None
        return (await session.execute(
            select(ApiTokenStore.id).where(
                ApiTokenStore.user_id == owner_id, ApiTokenStore.id == token_id)
        )).scalar_one_or_none()
    return None


def serialize_event(
    event: AuditEventStore,
    *,
    key_kind: Optional[str],
    key_public_id: Optional[str],
    key_name: Optional[str],
    pad_title: Optional[str],
) -> dict[str, Any]:
    metadata = sanitize_metadata(event.event_metadata)
    pad_id = metadata.get("pad_id") or (
        str(event.resource_id)
        if event.resource_type == "pad" and event.resource_id else None)
    version_id = metadata.get("version_id")
    diff_url = None
    if pad_id and version_id:
        # History panel diff: previous snapshot vs current pad.
        diff_url = f"/pad/{pad_id}?history={version_id}"
    elif pad_id:
        diff_url = f"/pad/{pad_id}"
    return {
        "id": str(event.id),
        "at": event.created_at.astimezone(timezone.utc).isoformat()
        if event.created_at else None,
        "key_kind": key_kind or metadata.get("key_kind"),
        "key_id": key_public_id,
        "key_name": key_name,
        "tool": metadata.get("tool") or event.action,
        "action": event.action,
        "result": metadata.get("result") or (
            "denied" if event.action.endswith("budget_exceeded") else "success"),
        "pad_id": pad_id,
        "pad_title": pad_title,
        "version_id": version_id,
        "diff_url": diff_url,
        "error_code": metadata.get("error_code"),
        "parent_key_id": metadata.get("parent_key_id"),
        "delegate_key_id": metadata.get("delegate_key_id"),
        "delegation_depth": metadata.get("delegation_depth"),
        "delegate_scopes": metadata.get("delegate_scopes"),
        "delegate_expires_at": metadata.get("delegate_expires_at"),
        "revoked_via": metadata.get("revoked_via"),
        "cascade_count": metadata.get("cascade_count"),
        "prev_hash": event.prev_hash,
        "event_hash": event.event_hash,
    }


async def query_journal(
    session: AsyncSession,
    owner_id: UUID,
    *,
    key_kind: Optional[str] = None,
    key_id: Optional[str] = None,
    result: Optional[str] = None,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    conditions = list(_journal_condition(owner_id))
    if key_kind and key_id:
        row_id = await _resolve_key_filter(session, owner_id, key_kind, key_id)
        if row_id is None:
            return []
        if key_kind == "mcp":
            conditions.append(or_(
                AuditEventStore.mcp_api_key_id == row_id,
                (AuditEventStore.resource_type == "mcp_api_key")
                & (AuditEventStore.resource_id == row_id),
            ))
        else:
            conditions.append(or_(
                AuditEventStore.api_token_id == row_id,
                (AuditEventStore.resource_type == "api_token")
                & (AuditEventStore.resource_id == row_id),
            ))
    if since is not None:
        conditions.append(AuditEventStore.created_at >= since)
    if until is not None:
        conditions.append(AuditEventStore.created_at <= until)
    # Result lives in metadata; filter in Python over a bounded window
    # so the query stays portable and the whitelist stays authoritative.
    fetch_limit = limit if not result else min(limit * 10, 5000)
    rows = (await session.execute(
        select(AuditEventStore).where(*conditions)
        .order_by(AuditEventStore.created_at.desc(), AuditEventStore.id.desc())
        .limit(fetch_limit).offset(offset if not result else 0)
    )).scalars().all()

    mcp_ids = {r.mcp_api_key_id for r in rows if r.mcp_api_key_id}
    mcp_ids |= {r.resource_id for r in rows
                if r.resource_type == "mcp_api_key" and r.resource_id}
    api_ids = {r.api_token_id for r in rows if r.api_token_id}
    api_ids |= {r.resource_id for r in rows
                if r.resource_type == "api_token" and r.resource_id}
    mcp_by_id = {}
    if mcp_ids:
        for row in (await session.execute(
            select(McpApiKey).where(McpApiKey.id.in_(mcp_ids))
        )).scalars().all():
            mcp_by_id[row.id] = row
    api_by_id = {}
    if api_ids:
        for row in (await session.execute(
            select(ApiTokenStore).where(ApiTokenStore.id.in_(api_ids))
        )).scalars().all():
            api_by_id[row.id] = row
    pad_ids = set()
    for row in rows:
        meta = sanitize_metadata(row.event_metadata)
        raw = meta.get("pad_id") or (
            str(row.resource_id) if row.resource_type == "pad" and row.resource_id else None)
        if raw:
            try:
                pad_ids.add(UUID(str(raw)))
            except ValueError:
                pass
    pad_titles = {}
    if pad_ids:
        for pad_id, title in (await session.execute(
            select(PadStore.id, PadStore.display_name).where(PadStore.id.in_(pad_ids))
        )).all():
            pad_titles[str(pad_id)] = title

    entries: list[dict[str, Any]] = []
    for row in rows:
        mcp_row = mcp_by_id.get(row.mcp_api_key_id) or (
            mcp_by_id.get(row.resource_id) if row.resource_type == "mcp_api_key" else None)
        api_row = api_by_id.get(row.api_token_id) or (
            api_by_id.get(row.resource_id) if row.resource_type == "api_token" else None)
        if mcp_row is not None:
            kind, public_id, name = "mcp", mcp_row.public_id, mcp_row.name or "Connexion MCP"
        elif api_row is not None:
            kind, public_id, name = "api", str(api_row.id), api_row.name
        else:
            kind = public_id = name = None
        meta = sanitize_metadata(row.event_metadata)
        pad_raw = meta.get("pad_id") or (
            str(row.resource_id) if row.resource_type == "pad" and row.resource_id else None)
        entry = serialize_event(
            row, key_kind=kind, key_public_id=public_id, key_name=name,
            pad_title=pad_titles.get(str(pad_raw)) if pad_raw else None,
        )
        if result and entry["result"] != result:
            continue
        entries.append(entry)
        if len(entries) >= limit:
            break
    return entries


CSV_FIELDS = (
    "at", "key_kind", "key_id", "key_name", "tool", "action", "result",
    "pad_id", "pad_title", "version_id", "diff_url", "error_code",
    "parent_key_id", "delegate_key_id", "delegation_depth",
    "delegate_scopes", "delegate_expires_at", "revoked_via",
    "cascade_count", "prev_hash", "event_hash", "id",
)


def render_csv(entries: list[dict[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(CSV_FIELDS), extrasaction="ignore")
    writer.writeheader()
    for entry in entries:
        writer.writerow({field: entry.get(field) or "" for field in CSV_FIELDS})
    return buffer.getvalue()


def verify_chain(entries: list[dict[str, Any]]) -> bool:
    """Offline check helper: chained entries (oldest first) link up."""
    chained = [e for e in entries if e.get("event_hash")]
    for previous, current in zip(chained, chained[1:]):
        if current.get("prev_hash") != previous.get("event_hash"):
            return False
    return True
