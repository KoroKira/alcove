"""Traceable agent delegation (#275): bounded, expiring mandates.

An agent credential (MCP key or API token) may delegate to a
sub-credential of the same kind, but only inside a mandate that is
strictly narrower than its own:

- delegation is opt-in per credential (``allow_delegation``, default
  false, owner-controlled); every ancestor must have opted in;
- delegate scopes are a non-empty subset of the mandant's scopes;
- each daily budget ceiling of the delegate is set and no higher than
  the mandant's when the mandant has one (an unlimited delegate under
  a capped mandant is an escalation, refused);
- the delegate always expires, no later than the mandant and at most
  ``MAX_DELEGATE_DAYS`` out;
- the workspace binding is inherited exactly (never widened, never
  silently dropped) and human-approval mode can only be kept or
  gained, never dropped;
- depth is capped (``MAX_DELEGATION_DEPTH``) and each mandant may
  hold at most ``MAX_ACTIVE_DELEGATES`` live delegates;
- revoking a credential revokes its whole subtree (cascade), and
  authentication re-walks the chain, so a delegate whose mandant was
  revoked, expired or narrowed after minting stops working even if a
  cascade was somehow missed.

Every mint, refusal and cascade revocation is written to the chained
agent journal (#261) by the credential services, with the mandate
(parent id, depth, scopes, expiry) in whitelisted metadata. This
module owns the pure mandate rules and the chain walks; secret
material stays in the two credential services.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

MAX_DELEGATION_DEPTH = 3
MAX_ACTIVE_DELEGATES = 10
MAX_DELEGATE_DAYS = 90

_BUDGET_FIELDS = ("daily_call_limit", "daily_write_limit", "daily_pad_limit")


class DelegationError(ValueError):
    """A refused mandate. ``code`` is journaled and returned to callers."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(
        tzinfo=timezone.utc)


def is_active(row: Any, now: Optional[datetime] = None) -> bool:
    now = now or datetime.now(timezone.utc)
    if getattr(row, "revoked_at", None) is not None:
        return False
    expires_at = _aware(getattr(row, "expires_at", None))
    return expires_at is None or expires_at > now


def validate_mandate(
    parent: Any,
    *,
    scopes: Iterable[str],
    expires_at: Optional[datetime],
    limits: dict[str, Optional[int]],
    require_approval: Optional[bool],
    allow_delegation: bool,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Check a requested mandate against the mandant row.

    Returns the normalised mandate (scopes sorted, expiry aware,
    approval resolved). Raises DelegationError on any escalation;
    callers journal the refusal before re-raising.
    """
    now = now or datetime.now(timezone.utc)
    if not is_active(parent, now):
        raise DelegationError(
            "parent_inactive",
            "The delegating credential is revoked or expired")
    if not getattr(parent, "allow_delegation", False):
        raise DelegationError(
            "delegation_not_allowed",
            "Delegation is not enabled on this credential; the owner "
            "must opt it in first")
    depth = int(getattr(parent, "delegation_depth", 0) or 0)
    if depth >= MAX_DELEGATION_DEPTH:
        raise DelegationError(
            "depth_exceeded",
            f"Delegation depth is capped at {MAX_DELEGATION_DEPTH}")

    requested = sorted({str(scope) for scope in scopes})
    parent_scopes = {str(scope) for scope in (parent.scopes or [])}
    if not requested or not set(requested) <= parent_scopes:
        raise DelegationError(
            "scope_escalation",
            "Delegate scopes must be a non-empty subset of the "
            "delegating credential's scopes")

    for field in _BUDGET_FIELDS:
        parent_limit = getattr(parent, field, None)
        child_limit = limits.get(field)
        if parent_limit is not None and (
                child_limit is None or child_limit > parent_limit):
            raise DelegationError(
                "budget_escalation",
                f"Delegate {field} must be set and no higher than "
                f"the delegating credential's ({parent_limit})")

    expires_at = _aware(expires_at)
    if expires_at is None or expires_at <= now:
        raise DelegationError(
            "expiry_escalation",
            "A delegate mandate must carry a future expiry")
    if expires_at > now + timedelta(days=MAX_DELEGATE_DAYS):
        raise DelegationError(
            "expiry_escalation",
            f"A delegate mandate expires within {MAX_DELEGATE_DAYS} days")
    parent_expiry = _aware(getattr(parent, "expires_at", None))
    if parent_expiry is not None and expires_at > parent_expiry:
        raise DelegationError(
            "expiry_escalation",
            "Delegate expiry must not exceed the delegating "
            "credential's expiry")

    parent_approval = bool(getattr(parent, "require_approval", False))
    if parent_approval and require_approval is False:
        raise DelegationError(
            "approval_dropped",
            "A delegate cannot drop the mandant's human-approval mode")

    return {
        "scopes": requested,
        "expires_at": expires_at,
        "require_approval": parent_approval or bool(require_approval),
        "allow_delegation": bool(allow_delegation),
        "delegation_depth": depth + 1,
        "workspace_id": getattr(parent, "workspace_id", None),
        **{field: limits.get(field) for field in _BUDGET_FIELDS},
    }


def mandate_metadata(
    *,
    parent_public_id: str,
    depth: int,
    scopes: Iterable[str],
    expires_at: Optional[datetime],
) -> dict[str, Any]:
    """Whitelisted journal metadata describing one mandate link."""
    return {
        "parent_key_id": str(parent_public_id),
        "delegation_depth": int(depth),
        "delegate_scopes": ",".join(sorted(str(s) for s in scopes)),
        "delegate_expires_at": (
            _aware(expires_at).isoformat() if expires_at else None),
    }


async def ancestors(session: AsyncSession, model: Any, row: Any) -> list:
    """Mandant chain of ``row``, immediate parent first, root last.

    Bounded and cycle-safe: a corrupt parent loop terminates instead
    of walking forever (and then fails the active-chain check).
    """
    chain = []
    seen = {row.id}
    parent_id = getattr(row, "delegated_from_id", None)
    while parent_id is not None and len(chain) <= MAX_DELEGATION_DEPTH + 1:
        if parent_id in seen:
            break
        seen.add(parent_id)
        parent = (await session.execute(
            select(model).where(model.id == parent_id)
        )).scalar_one_or_none()
        if parent is None:
            break
        chain.append(parent)
        parent_id = getattr(parent, "delegated_from_id", None)
    return chain


def _within_mandate(child: Any, parent: Any) -> bool:
    """True when ``child`` still fits inside ``parent``'s current mandate."""
    if not {str(s) for s in (child.scopes or [])} <= {
            str(s) for s in (parent.scopes or [])}:
        return False
    for field in _BUDGET_FIELDS:
        parent_limit = getattr(parent, field, None)
        child_limit = getattr(child, field, None)
        if parent_limit is not None and (
                child_limit is None or child_limit > parent_limit):
            return False
    parent_expiry = _aware(getattr(parent, "expires_at", None))
    child_expiry = _aware(getattr(child, "expires_at", None))
    if parent_expiry is not None and (
            child_expiry is None or child_expiry > parent_expiry):
        return False
    if getattr(parent, "workspace_id", None) != getattr(
            child, "workspace_id", None):
        return False
    if getattr(parent, "require_approval", False) and not getattr(
            child, "require_approval", False):
        return False
    return True


async def chain_is_active(
    session: AsyncSession, model: Any, row: Any,
    now: Optional[datetime] = None,
) -> bool:
    """Authentication-time check for a delegate row.

    Roots (no mandant) always pass; the caller already checked the
    row itself. A delegate passes only when every ancestor is still
    active and every link still fits inside its mandant's current
    mandate, so revoking, expiring or narrowing a mandant kills the
    subtree even without the revocation cascade.
    """
    if getattr(row, "delegated_from_id", None) is None:
        return True
    now = now or datetime.now(timezone.utc)
    chain = await ancestors(session, model, row)
    if not chain or chain[-1].delegated_from_id is not None:
        return False  # missing or cyclic ancestry: fail closed
    child = row
    for parent in chain:
        if not is_active(parent, now) or not _within_mandate(child, parent):
            return False
        child = parent
    return True


async def assert_ancestors_allow_delegation(
    session: AsyncSession, model: Any, parent: Any,
) -> None:
    """Every ancestor must still have delegation opted in.

    Turning ``allow_delegation`` off on a root therefore stops all
    further minting in its subtree, not just direct delegates.
    """
    for ancestor in await ancestors(session, model, parent):
        if not getattr(ancestor, "allow_delegation", False):
            raise DelegationError(
                "delegation_not_allowed",
                "Delegation was disabled on an ancestor credential")
        if not is_active(ancestor):
            raise DelegationError(
                "parent_inactive",
                "An ancestor credential is revoked or expired")


async def active_delegate_count(
    session: AsyncSession, model: Any, parent_id: UUID,
    now: Optional[datetime] = None,
) -> int:
    now = now or datetime.now(timezone.utc)
    return (await session.execute(
        select(func.count()).select_from(model).where(
            model.delegated_from_id == parent_id,
            model.revoked_at.is_(None),
            (model.expires_at.is_(None)) | (model.expires_at > now),
        )
    )).scalar_one()


async def assert_delegate_capacity(
    session: AsyncSession, model: Any, parent_id: UUID,
) -> None:
    if await active_delegate_count(session, model, parent_id) \
            >= MAX_ACTIVE_DELEGATES:
        raise DelegationError(
            "delegate_limit",
            f"This credential already has {MAX_ACTIVE_DELEGATES} "
            "active delegates; revoke one first")


async def descendants(session: AsyncSession, model: Any, root_id: UUID) -> list:
    """Whole subtree below ``root_id``, breadth-first (parents first)."""
    found: list = []
    frontier = [root_id]
    seen = {root_id}
    while frontier:
        rows = (await session.execute(
            select(model).where(model.delegated_from_id.in_(frontier))
            .order_by(model.created_at.asc())
        )).scalars().all()
        frontier = []
        for row in rows:
            if row.id in seen:
                continue
            seen.add(row.id)
            found.append(row)
            frontier.append(row.id)
    return found


async def revoke_descendants(
    session: AsyncSession, model: Any, root: Any,
    now: Optional[datetime] = None,
) -> list:
    """Stamp revoked_at on every live descendant. Caller journals,
    cancels proposals and commits. Returns the newly revoked rows."""
    now = now or datetime.now(timezone.utc)
    revoked = []
    for row in await descendants(session, model, root.id):
        if row.revoked_at is None:
            row.revoked_at = now
            revoked.append(row)
    return revoked


async def assert_budget_not_below_delegates(
    session: AsyncSession, model: Any, row: Any,
    changes: dict[str, Optional[int]],
) -> None:
    """Refuse narrowing a mandant below a live delegate's mandate.

    Without this, an owner lowering a parent ceiling would silently
    leave a delegate above its mandate (authentication would then
    fail closed, which is safe but opaque). Refusing up front keeps
    the mandate readable: revoke or narrow the delegates first.
    """
    if not changes:
        return
    now = datetime.now(timezone.utc)
    for child in await descendants(session, model, row.id):
        if not is_active(child, now):
            continue
        # Only direct links constrain the edited row; deeper links
        # are already bounded by their own mandant.
        if child.delegated_from_id != row.id:
            continue
        for field, new_limit in changes.items():
            if new_limit is None:
                continue
            child_limit = getattr(child, field, None)
            if child_limit is None or child_limit > new_limit:
                raise DelegationError(
                    "budget_below_delegate",
                    f"An active delegate holds {field}="
                    f"{child_limit if child_limit is not None else 'unlimited'}; "
                    "revoke or narrow it before lowering this ceiling")
