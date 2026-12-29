"""Followed sources (#506): CRUD, manual check, bounded digest, inbox.

A source is an opt-in RSS/Atom feed the owner follows by URL -- no
platform scraping, no external account. A disabled source is never
fetched (checked at creation/update time, enforced again by the
periodic poller's own query, see ``services.source_feeds``). Deleting
a source removes only its own rows (cascade on ``source_entries``);
it never touches pads or any already-captured capture-inbox (#501)
item -- those were never written by this feature and carry no FK back
to the source.

A non-duplicate entry is a "proposal to validate": :func:`pending_proposals`
surfaces it, bounded, inside the real capture inbox (``GET /api/inbox``,
see ``routers.capture_inbox_router``) rather than only in this feature's
own settings digest, so the owner sees it where every other capture
lands. Nothing here ever creates a pad by itself -- :func:`capture_entry`
is the one explicit gesture ("Capturer"), reachable equally from the
digest screen or from the inbox, and it is idempotent (an already
captured or already duplicate entry refuses a second capture), so an
entry can never be captured twice nor show up twice.

Strictly owner-scoped throughout: every lookup filters on
``owner_id == principal.id``, so a stranger's request for someone
else's source or digest entry gets the same 404 as a request for an
id that does not exist -- no distinction leaks which is true.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from application.errors import (
    ApplicationError,
    ConflictError,
    ResourceNotFoundError,
    ValidationError,
)
from application.principal import Principal
from database.models.source_feed_model import SourceEntryStore, SourceFeedStore
from database.models.user_model import UserStore
from services.public_http import validate_public_url
from services.source_feeds import (
    DIGEST_MAX_ITEMS,
    DIGEST_SOURCE_MAX_ITEMS,
    MAX_SOURCES_PER_OWNER,
    MIN_MANUAL_CHECK_INTERVAL_SECONDS,
    check_source,
)

MAX_SOURCE_URL_CHARS = 2048
MAX_SOURCE_LABEL_CHARS = 120
# How many "new" entries the capture inbox (#501) shows at once: a small,
# fixed slice of the bounded digest, never the whole digest history.
INBOX_PROPOSALS_LIMIT = 20


class RateLimitedError(ApplicationError):
    code = "rate_limited"
    status_code = 429


class SourceCapReachedError(ApplicationError):
    code = "source_cap_reached"
    status_code = 409


async def _owned_source(
    session: AsyncSession, owner_id: UUID, source_id: UUID,
) -> SourceFeedStore:
    row = (await session.execute(
        select(SourceFeedStore).where(
            SourceFeedStore.id == source_id, SourceFeedStore.owner_id == owner_id,
        )
    )).scalar_one_or_none()
    if row is None:
        raise ResourceNotFoundError("Source introuvable.")
    return row


def _serialize_source(row: SourceFeedStore) -> dict:
    return {
        "id": str(row.id),
        "url": row.url,
        "label": row.label,
        "enabled": bool(row.enabled),
        "last_checked_at": row.last_checked_at.isoformat() if row.last_checked_at else None,
        "next_check_at": row.next_check_at.isoformat() if row.next_check_at else None,
        "last_check_ok": row.last_check_ok,
        "last_check_error": row.last_check_error,
        "last_new_count": row.last_new_count or 0,
        "last_duplicate_count": row.last_duplicate_count or 0,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _serialize_entry(row: SourceEntryStore, *, source_label: Optional[str] = None) -> dict:
    return {
        "id": str(row.id),
        "source_id": str(row.source_id),
        "source_label": source_label,
        "title": row.title,
        "summary": row.summary,
        "canonical_url": row.canonical_url,
        "published_at": row.published_at.isoformat() if row.published_at else None,
        "discovered_at": row.created_at.isoformat() if row.created_at else None,
        "status": row.status,
        "duplicate_reason": row.duplicate_reason,
        "captured_at": row.captured_at.isoformat() if row.captured_at else None,
    }


async def list_sources(session: AsyncSession, principal: Principal) -> list[dict]:
    rows = (await session.execute(
        select(SourceFeedStore)
        .where(SourceFeedStore.owner_id == principal.id)
        .order_by(SourceFeedStore.created_at.desc())
        .limit(MAX_SOURCES_PER_OWNER)
    )).scalars().all()
    return [_serialize_source(row) for row in rows]


async def create_source(
    session: AsyncSession, principal: Principal, *, url: str, label: Optional[str] = None,
) -> dict:
    url = (url or "").strip()
    if not url or len(url) > MAX_SOURCE_URL_CHARS:
        raise ValidationError(
            f"url doit être une URL http(s) non vide (max {MAX_SOURCE_URL_CHARS} caractères).")
    if not url.lower().startswith(("http://", "https://")):
        raise ValidationError("url doit être une URL http(s).")
    clean_label = (label or "").strip()[:MAX_SOURCE_LABEL_CHARS] or None
    # SSRF-hardened: scheme/port/credentials + every DNS answer required
    # public (services.public_http). Raises HTTPException(400) on a
    # blocked target (localhost, private/link-local IP, javascript:/
    # file:...), which the router surfaces as-is.
    await validate_public_url(url)

    # Serialise the cap check per owner (mirrors routers.webhooks_router):
    # lock the owner row so two concurrent creations cannot both pass
    # the count check and land at MAX_SOURCES_PER_OWNER + 1.
    owner = (await session.execute(
        select(UserStore.id).where(UserStore.id == principal.id).with_for_update()
    )).scalar_one_or_none()
    if owner is None:
        raise ResourceNotFoundError("Compte introuvable.")
    count = (await session.execute(
        select(func.count()).select_from(SourceFeedStore)
        .where(SourceFeedStore.owner_id == principal.id)
    )).scalar_one()
    if count >= MAX_SOURCES_PER_OWNER:
        raise SourceCapReachedError(
            f"Limite de {MAX_SOURCES_PER_OWNER} sources atteinte : "
            "supprimez-en une d'abord.")

    row = SourceFeedStore(
        id=uuid4(), owner_id=principal.id, url=url, label=clean_label, enabled=True,
        # Due immediately: the first check runs on the periodic poller's
        # next tick (services.source_feeds.POLL_INTERVAL_SECONDS), or
        # sooner via an explicit "check now".
        next_check_at=datetime.now(timezone.utc),
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _serialize_source(row)


async def update_source(
    session: AsyncSession, principal: Principal, source_id: UUID, *,
    label: Optional[str] = None, enabled: Optional[bool] = None,
) -> dict:
    row = await _owned_source(session, principal.id, source_id)
    if label is not None:
        row.label = label.strip()[:MAX_SOURCE_LABEL_CHARS] or None
    if enabled is not None and enabled != row.enabled:
        row.enabled = enabled
        if enabled:
            # Re-enabling is due right away rather than waiting out
            # whatever schedule a long-disabled source was left on.
            row.next_check_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(row)
    return _serialize_source(row)


async def delete_source(session: AsyncSession, principal: Principal, source_id: UUID) -> None:
    row = await _owned_source(session, principal.id, source_id)
    await session.delete(row)
    await session.commit()


async def check_source_now(
    session: AsyncSession, principal: Principal, source_id: UUID,
) -> dict:
    row = await _owned_source(session, principal.id, source_id)
    if not row.enabled:
        raise ValidationError("Activez la source avant de la vérifier.")
    now = datetime.now(timezone.utc)
    last_manual_check_at = row.last_manual_check_at
    if last_manual_check_at is not None:
        # SQLite (unit tests) round-trips DateTime(timezone=True) as
        # naive; Postgres (production) never does. Normalize rather
        # than assume either.
        if last_manual_check_at.tzinfo is None:
            last_manual_check_at = last_manual_check_at.replace(tzinfo=timezone.utc)
        elapsed = (now - last_manual_check_at).total_seconds()
        if elapsed < MIN_MANUAL_CHECK_INTERVAL_SECONDS:
            raise RateLimitedError(
                "Vérification manuelle trop récente, réessayez dans "
                f"{int(MIN_MANUAL_CHECK_INTERVAL_SECONDS - elapsed)} s.")
    row.last_manual_check_at = now
    result = await check_source(session, row, now=now)
    return {"source": _serialize_source(row), **result}


async def global_digest(
    session: AsyncSession, principal: Principal, *, limit: int = DIGEST_MAX_ITEMS,
) -> dict:
    limit = max(1, min(int(limit), DIGEST_MAX_ITEMS))
    rows = (await session.execute(
        select(SourceEntryStore, SourceFeedStore.label, SourceFeedStore.url)
        .join(SourceFeedStore, SourceFeedStore.id == SourceEntryStore.source_id)
        .where(SourceEntryStore.owner_id == principal.id)
        .order_by(SourceEntryStore.created_at.desc())
        .limit(limit)
    )).all()
    items = [
        _serialize_entry(entry, source_label=label or url)
        for entry, label, url in rows
    ]
    return {"items": items}


async def source_digest(
    session: AsyncSession, principal: Principal, source_id: UUID, *,
    limit: int = DIGEST_SOURCE_MAX_ITEMS,
) -> dict:
    source = await _owned_source(session, principal.id, source_id)
    limit = max(1, min(int(limit), DIGEST_SOURCE_MAX_ITEMS))
    rows = (await session.execute(
        select(SourceEntryStore)
        .where(SourceEntryStore.source_id == source.id)
        .order_by(SourceEntryStore.created_at.desc())
        .limit(limit)
    )).scalars().all()
    source_label = source.label or source.url
    return {
        "source": _serialize_source(source),
        "items": [_serialize_entry(row, source_label=source_label) for row in rows],
    }


async def pending_proposals(
    session: AsyncSession, principal: Principal, *, limit: int = INBOX_PROPOSALS_LIMIT,
) -> list[dict]:
    """Non-duplicate entries awaiting a "Capturer" gesture, owner-scoped.

    Merged into the capture inbox (#501, ``GET /api/inbox``) as a small
    bounded slice: a duplicate or already-captured entry never appears
    here, so an entry leaves this list exactly once, the moment it is
    captured (or the moment its source is deleted). Never a query
    proportional to the library -- a single indexed, limited select on
    ``source_entries``.
    """
    limit = max(1, min(int(limit), INBOX_PROPOSALS_LIMIT))
    rows = (await session.execute(
        select(SourceEntryStore, SourceFeedStore.label, SourceFeedStore.url)
        .join(SourceFeedStore, SourceFeedStore.id == SourceEntryStore.source_id)
        .where(SourceEntryStore.owner_id == principal.id, SourceEntryStore.status == "new")
        .order_by(SourceEntryStore.created_at.desc())
        .limit(limit)
    )).all()
    return [_serialize_entry(entry, source_label=label or url) for entry, label, url in rows]


async def capture_entry(
    session: AsyncSession, principal: Principal, entry_id: UUID,
) -> dict:
    """The owner's explicit gesture: turn one digest entry into a pad.

    This is the *only* way a followed source ever produces a pad --
    never automatic, never for a duplicate. Reuses the exact capture
    pipeline every other URL capture goes through (SSRF-guarded fetch,
    ``inbox_captured=true``, then the same best-effort inbox-triage
    suggestion other captures get), so a captured feed item behaves
    exactly like any other captured link from here on.
    """
    row = (await session.execute(
        select(SourceEntryStore).where(
            SourceEntryStore.id == entry_id, SourceEntryStore.owner_id == principal.id,
        )
    )).scalar_one_or_none()
    if row is None:
        raise ResourceNotFoundError("Entrée introuvable.")
    if row.status == "captured":
        raise ConflictError("Cette entrée a déjà été capturée.")
    if row.status == "duplicate":
        raise ValidationError("Cette entrée est un doublon : elle existe déjà dans votre bibliothèque.")
    if not row.canonical_url:
        raise ValidationError("Cette entrée n'a pas de lien capturable.")

    from application.capture import CaptureService
    from application.capture_inbox import generate_proposal_for_capture
    from application.pad_writes import PadWriteService

    pad, _replayed, _fetched = await CaptureService(PadWriteService(session)).capture(
        principal, url=row.canonical_url, title=row.title,
        tags=["source-feed"], idempotency_key=f"source-entry-{row.id}",
    )
    if not _replayed:
        await generate_proposal_for_capture(session, principal, UUID(pad["id"]))
    row.status = "captured"
    row.captured_at = datetime.now(timezone.utc)
    row.captured_pad_id = UUID(pad["id"])
    await session.commit()
    return {"pad": pad, "entry": _serialize_entry(row, source_label=None)}
