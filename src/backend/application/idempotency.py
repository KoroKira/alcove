"""Server-side idempotency for retried agent/API writes (#264).

One reservation row per (principal, credential scope, operation, key).
The first call reserves the key, performs the write and stores its
response; a retry with the same key and the same payload replays that
response without re-running the write, so a network retry can never
create a duplicate pad or append the same text twice. The same key
with a different payload is an explicit conflict, never a silent
overwrite, and the optimistic ``expected_updated_at`` checks of the
first call are untouched (idempotency replays a *logical* operation,
it does not mask a real edit conflict).

Records expire after :data:`IDEMPOTENCY_TTL` (7 days): an expired key
may be reused for a new operation, and expired rows of the calling
principal are purged opportunistically on each reservation so the
table stays bounded without a separate cron. A reservation whose
response was never stored (crash between reserve and completion) is
reported as in-progress, then becomes reclaimable after
:data:`IN_PROGRESS_STALE_AFTER` so a crashed call cannot block its
key for the whole TTL.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Sequence
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from application.errors import ConflictError, ValidationError
from database.models import IdempotencyRecordStore

IDEMPOTENCY_TTL = timedelta(days=7)
IN_PROGRESS_STALE_AFTER = timedelta(minutes=10)
MAX_KEY_LENGTH = 200


def request_hash(payload: Any) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_key(key: str) -> str:
    if not isinstance(key, str) or not 1 <= len(key) <= MAX_KEY_LENGTH or not key.strip():
        raise ValidationError(
            "Idempotency key must contain between 1 and 200 characters"
        )
    return key


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _expires_at(record: IdempotencyRecordStore) -> Optional[datetime]:
    explicit = _aware(record.expires_at)
    if explicit is not None:
        return explicit
    created = _aware(record.created_at)
    return created + IDEMPOTENCY_TTL if created is not None else None


def is_expired(record: IdempotencyRecordStore, now: datetime) -> bool:
    expires = _expires_at(record)
    return expires is not None and expires <= now


def _is_stale_in_progress(record: IdempotencyRecordStore, now: datetime) -> bool:
    if record.response is not None:
        return False
    created = _aware(record.created_at)
    return created is not None and created + IN_PROGRESS_STALE_AFTER <= now


async def _find(
    session: AsyncSession,
    principal_id: UUID,
    scopes: Sequence[str],
    operation: str,
    key: str,
) -> Optional[IdempotencyRecordStore]:
    rows = (await session.execute(
        select(IdempotencyRecordStore).where(
            IdempotencyRecordStore.principal_id == principal_id,
            IdempotencyRecordStore.scope.in_(list(scopes)),
            IdempotencyRecordStore.operation == operation,
            IdempotencyRecordStore.idempotency_key == key,
        )
    )).scalars().all()
    for scope in scopes:  # primary scope wins over any legacy fallback
        for row in rows:
            if row.scope == scope:
                return row
    return rows[0] if rows else None


async def purge_expired(
    session: AsyncSession, principal_id: UUID, now: datetime, *, limit: int = 500
) -> int:
    """Delete this principal's expired reservations (bounded batch)."""
    expired_ids = (await session.execute(
        select(IdempotencyRecordStore.id).where(
            IdempotencyRecordStore.principal_id == principal_id,
            IdempotencyRecordStore.expires_at.is_not(None),
            IdempotencyRecordStore.expires_at <= now,
        ).limit(limit)
    )).scalars().all()
    if not expired_ids:
        return 0
    await session.execute(
        delete(IdempotencyRecordStore).where(
            IdempotencyRecordStore.id.in_(expired_ids)
        )
    )
    return len(expired_ids)


async def reserve(
    session: AsyncSession,
    *,
    principal_id: UUID,
    scope: str,
    operation: str,
    key: Optional[str],
    payload: Any,
    legacy_scopes: Sequence[str] = (),
    now: Optional[datetime] = None,
) -> tuple[Optional[IdempotencyRecordStore], Optional[dict[str, Any]]]:
    """Reserve ``key`` or return the stored replay.

    Returns ``(record, None)`` when the caller must perform the write
    and then store its response on ``record`` (same transaction for
    the API pad writes, :func:`complete` for MCP dispatch), or
    ``(record, replay)`` when an identical call already completed.
    ``key=None`` is the historical behaviour: ``(None, None)`` and the
    caller writes exactly as before.
    """
    if key is None:
        return None, None
    validate_key(key)
    now = now or datetime.now(timezone.utc)
    digest = request_hash(payload)
    scopes = (scope, *[s for s in legacy_scopes if s != scope])

    await purge_expired(session, principal_id, now)
    existing = await _find(session, principal_id, scopes, operation, key)
    if existing is not None:
        if is_expired(existing, now) or _is_stale_in_progress(existing, now):
            await session.delete(existing)
            await session.flush()
        elif existing.request_hash != digest:
            raise ConflictError(
                "Idempotency key was already used with a different request"
            )
        elif existing.response is None:
            raise ConflictError(
                "An identical mutation is already in progress; "
                "retry with the same idempotency key in a few seconds"
            )
        else:
            return existing, existing.response

    record = IdempotencyRecordStore(
        principal_id=principal_id,
        scope=scope,
        operation=operation,
        idempotency_key=key,
        request_hash=digest,
        expires_at=now + IDEMPOTENCY_TTL,
    )
    session.add(record)
    try:
        await session.flush()
    except IntegrityError:
        # A concurrent call with the same key won the unique index.
        await session.rollback()
        winner = await _find(session, principal_id, scopes, operation, key)
        if winner is not None and winner.request_hash != digest:
            raise ConflictError(
                "Idempotency key was already used with a different request"
            ) from None
        if winner is not None and winner.response is not None \
                and not is_expired(winner, now):
            return winner, winner.response
        raise ConflictError(
            "An identical mutation is already in progress; "
            "retry with the same idempotency key in a few seconds"
        ) from None
    return record, None


async def complete(
    session: AsyncSession,
    record_id: UUID,
    response: dict[str, Any],
    resource_id: Optional[UUID] = None,
) -> bool:
    """Store the first call's response for later replays."""
    result = await session.execute(
        update(IdempotencyRecordStore)
        .where(IdempotencyRecordStore.id == record_id)
        .values(response=response, resource_id=resource_id)
    )
    await session.commit()
    return bool(result.rowcount)


async def abandon(session: AsyncSession, record_id: UUID) -> None:
    """Release a reservation whose write was refused before any effect
    (validation/conflict/budget), so a corrected retry may proceed."""
    await session.execute(
        delete(IdempotencyRecordStore).where(
            IdempotencyRecordStore.id == record_id,
            IdempotencyRecordStore.response.is_(None),
        )
    )
    await session.commit()
