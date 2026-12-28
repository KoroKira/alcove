"""Dated pad verification (#465).

A human editor attests that a pad's content is current, optionally
until an expiry date. The status is *derived* from the stored facts
(verified_at / verification_expires_at / verification_stale_at),
never stored itself, so expiry needs no cron and every reader --
REST, search, MCP -- computes the same answer from the same columns:

- ``unverified``   never verified (all facts NULL);
- ``verified``     verified, not edited since, not past expiry;
- ``expired``      verified, not edited since, expiry reached;
- ``needs_review`` content edited after verification (the
  ``pads_verification_stale`` trigger stamps verification_stale_at
  on every ``data`` write; see database/models/pad_model.py).

Verification is a human gesture: the REST endpoint is session-only
and there is deliberately no MCP/API-token tool for it, so an agent
can read the status but can never verify its own output. Editing a
verified pad -- including through MCP -- flips it to needs_review,
with the snapshot taken at verification time kept as the reference
for the diff (``verified_version_id``).
"""

from __future__ import annotations

import difflib
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.pad_model import PadStore
from database.models.version_model import PadVersion

VERIFICATION_STATUSES = ("unverified", "verified", "expired", "needs_review")
# Filters a caller may ask search/index/MCP for. "unverified" is a
# valid status but not a useful search filter; keep the surface to
# the three states a reviewer actually hunts for.
VERIFICATION_FILTERS = ("verified", "expired", "needs_review")

MAX_EXPIRY_DAYS = 3650
_DIFF_MAX_LINES = 200
_DIFF_MAX_CHARS = 20_000


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def verification_status(pad: Any, now: Optional[datetime] = None) -> str:
    """Derived status of a pad-like object (PadStore row or domain Pad)."""
    verified_at = _aware(getattr(pad, "verified_at", None))
    if verified_at is None:
        return "unverified"
    stale_at = _aware(getattr(pad, "verification_stale_at", None))
    if stale_at is not None and stale_at > verified_at:
        return "needs_review"
    expires_at = _aware(getattr(pad, "verification_expires_at", None))
    if expires_at is not None and expires_at <= (now or datetime.now(timezone.utc)):
        return "expired"
    return "verified"


def verification_dict(
    pad: Any, now: Optional[datetime] = None
) -> Optional[dict]:
    """Wire shape, or None for a never-verified pad (payloads stay lean:
    the index page strips None fields, so unverified pads cost 0 bytes).
    """
    status = verification_status(pad, now)
    if status == "unverified":
        return None
    def iso(value):
        value = _aware(value)
        return value.isoformat() if value else None
    version_id = getattr(pad, "verified_version_id", None)
    return {
        "status": status,
        "verified_by_name": getattr(pad, "verified_by_name", None) or None,
        "verified_at": iso(getattr(pad, "verified_at", None)),
        "expires_at": iso(getattr(pad, "verification_expires_at", None)),
        "stale_at": iso(getattr(pad, "verification_stale_at", None)),
        "verified_version_id": str(version_id) if version_id else None,
    }


def verification_condition(status: str, now: Optional[datetime] = None):
    """SQL form of ``verification_status(...) == status`` on PadStore.

    Must agree with the Python derivation exactly; both read the same
    three columns. ``verified``/``expired``/``needs_review`` probe the
    partial ix_pads_verification_expiry index; the condition is a
    plain AND on top of the readable boundary, so a filtered search
    stays bounded by the caller's limit like every other search.
    """
    if status not in VERIFICATION_FILTERS:
        raise ValueError(f"Unknown verification filter: {status}")
    now = now or datetime.now(timezone.utc)
    not_stale = or_(
        PadStore.verification_stale_at.is_(None),
        PadStore.verification_stale_at <= PadStore.verified_at,
    )
    if status == "needs_review":
        return and_(
            PadStore.verified_at.is_not(None),
            PadStore.verification_stale_at.is_not(None),
            PadStore.verification_stale_at > PadStore.verified_at,
        )
    if status == "expired":
        return and_(
            PadStore.verified_at.is_not(None),
            not_stale,
            PadStore.verification_expires_at.is_not(None),
            PadStore.verification_expires_at <= now,
        )
    return and_(
        PadStore.verified_at.is_not(None),
        not_stale,
        or_(
            PadStore.verification_expires_at.is_(None),
            PadStore.verification_expires_at > now,
        ),
    )


def resolve_expiry(
    *,
    expires_in_days: Optional[int] = None,
    expires_at: Optional[datetime] = None,
    now: Optional[datetime] = None,
) -> Optional[datetime]:
    """Validate the configurable expiry; None means no expiry."""
    if expires_in_days is not None and expires_at is not None:
        raise ValueError("Pass expires_in_days or expires_at, not both")
    now = now or datetime.now(timezone.utc)
    if expires_in_days is not None:
        if not 1 <= expires_in_days <= MAX_EXPIRY_DAYS:
            raise ValueError(
                f"expires_in_days must be between 1 and {MAX_EXPIRY_DAYS}"
            )
        return now + timedelta(days=expires_in_days)
    if expires_at is not None:
        expires_at = _aware(expires_at)
        if expires_at <= now:
            raise ValueError("expires_at must be in the future")
        if expires_at > now + timedelta(days=MAX_EXPIRY_DAYS):
            raise ValueError(f"expires_at is more than {MAX_EXPIRY_DAYS} days out")
        return expires_at
    return None


async def verify_pad(
    session: AsyncSession,
    pad_id: UUID,
    *,
    user_id: UUID,
    user_name: str,
    expires_at: Optional[datetime],
    now: Optional[datetime] = None,
) -> PadStore:
    """Record a human verification of the pad's current content.

    Snapshots the current ``data`` as a protected ``verification``
    version (reused when the previous verification snapshot already
    holds exactly this data, so re-verifying an unchanged pad does
    not pile up identical snapshots), then stamps the facts and
    clears any stale mark. Caller owns authorization (editor+,
    session principal) -- this function only writes.
    """
    now = now or datetime.now(timezone.utc)
    store = (await session.execute(
        select(PadStore).where(
            PadStore.id == pad_id, PadStore.deleted_at.is_(None)
        )
    )).scalar_one_or_none()
    if store is None:
        raise LookupError("Pad not found")

    version_id = store.verified_version_id
    reuse = False
    if version_id is not None:
        previous = (await session.execute(
            select(PadVersion.data).where(
                PadVersion.id == version_id, PadVersion.pad_id == pad_id
            )
        )).scalar_one_or_none()
        reuse = previous is not None and previous == store.data
    if not reuse:
        version = await PadVersion.create(
            session, pad_id=pad_id, data=store.data,
            pad_type=store.pad_type or "canvas", reason="verification",
        )
        version_id = version.id

    updated = (await session.execute(
        update(PadStore)
        .where(PadStore.id == pad_id, PadStore.deleted_at.is_(None))
        .values(
            verified_by_id=user_id,
            verified_by_name=(user_name or "")[:200] or None,
            verified_at=now,
            verification_expires_at=expires_at,
            verified_version_id=version_id,
            verification_stale_at=None,
        )
        .returning(PadStore)
        .execution_options(populate_existing=True, synchronize_session=False)
    )).scalar_one_or_none()
    if updated is None:
        await session.rollback()
        raise LookupError("Pad not found")
    await session.commit()
    return updated


async def clear_verification(session: AsyncSession, pad_id: UUID) -> PadStore:
    """Remove the verification entirely (back to unverified).

    The snapshot version is kept in history; only the attestation
    facts are cleared.
    """
    updated = (await session.execute(
        update(PadStore)
        .where(PadStore.id == pad_id, PadStore.deleted_at.is_(None))
        .values(
            verified_by_id=None,
            verified_by_name=None,
            verified_at=None,
            verification_expires_at=None,
            verified_version_id=None,
            verification_stale_at=None,
        )
        .returning(PadStore)
        .execution_options(populate_existing=True, synchronize_session=False)
    )).scalar_one_or_none()
    if updated is None:
        await session.rollback()
        raise LookupError("Pad not found")
    await session.commit()
    return updated


def _document_content(data: Any) -> Optional[str]:
    if isinstance(data, dict) and isinstance(data.get("content"), str):
        return data["content"]
    return None


def verification_diff(current_data: Any, verified_data: Any) -> dict:
    """Bounded diff between the verified snapshot and current content.

    Document pads get a unified text diff (capped lines/chars, with
    an honest ``truncated`` flag); structured pads get the top-level
    keys whose value changed. Never ships two full pad bodies.
    """
    current_text = _document_content(current_data)
    verified_text = _document_content(verified_data)
    if current_text is not None and verified_text is not None:
        lines = list(difflib.unified_diff(
            verified_text.splitlines(),
            current_text.splitlines(),
            fromfile="verified",
            tofile="current",
            lineterm="",
        ))
        truncated = len(lines) > _DIFF_MAX_LINES
        text = "\n".join(lines[:_DIFF_MAX_LINES])
        if len(text) > _DIFF_MAX_CHARS:
            text = text[:_DIFF_MAX_CHARS]
            truncated = True
        return {
            "kind": "text",
            "changed": current_text != verified_text,
            "diff": text,
            "truncated": truncated,
        }
    current = current_data if isinstance(current_data, dict) else {}
    verified = verified_data if isinstance(verified_data, dict) else {}
    changed_keys = sorted(
        key for key in set(current) | set(verified)
        if json.dumps(current.get(key), sort_keys=True, default=str)
        != json.dumps(verified.get(key), sort_keys=True, default=str)
    )
    return {"kind": "structured", "changed": bool(changed_keys),
            "changed_keys": changed_keys, "truncated": False}
