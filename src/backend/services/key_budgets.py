"""Per-key daily budgets for MCP keys and API tokens (issue #262).

A key may carry three optional daily ceilings -- calls, writes and pads
created. ``None`` (the default for every existing and new key) means
unlimited, so enabling the feature changes nothing until an owner sets a
ceiling in Settings. Counters live on the credential row itself
(``usage_day`` + ``calls_today`` / ``writes_today`` / ``pads_today``) and
are charged with a single conditional UPDATE: the row lock serialises
concurrent charges and the WHERE clause re-checks the ceiling against
the already-incremented counter, so two parallel calls can never both
slip past the last unit of budget. A refused charge increments nothing
(all-or-nothing across the three dimensions).

The budget day is the UTC calendar day; ``resets_at`` is the next UTC
midnight. This is deliberately simple and identical for every
deployment (self-managed clients included) rather than per-user
timezone state.

Alerts: crossing 80 % of a ceiling, then reaching 100 %, each produce
one alert the caller turns into an in-app ``key_budget`` notification.
Crossing is derived from the before/after counters of the charge that
crossed, so it fires once per day per ceiling (counters only grow
within a day). Refusals are audit-logged by the caller, never notified
one by one.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import case, select, update
from sqlalchemy.ext.asyncio import AsyncSession

# dimension -> (limit column, counter column)
BUDGET_DIMENSIONS = {
    "calls": ("daily_call_limit", "calls_today"),
    "writes": ("daily_write_limit", "writes_today"),
    "pads": ("daily_pad_limit", "pads_today"),
}

MAX_DAILY_LIMIT = 1_000_000
ALERT_THRESHOLD = 0.8


class BudgetExceeded(Exception):
    """A charge was refused because a daily ceiling is already reached."""

    def __init__(self, budget: str, limit: int, used: int, resets_at: datetime):
        super().__init__(
            f"Daily {budget} budget reached ({used}/{limit}); "
            f"resets at {resets_at.isoformat()}"
        )
        self.budget = budget
        self.limit = limit
        self.used = used
        self.resets_at = resets_at

    @property
    def retry_after(self) -> int:
        seconds = (self.resets_at - datetime.now(timezone.utc)).total_seconds()
        return max(1, math.ceil(seconds))

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": "budget_exceeded",
            "budget": self.budget,
            "limit": self.limit,
            "used": self.used,
            "resets_at": self.resets_at.isoformat(),
        }


@dataclass(frozen=True)
class BudgetAlert:
    """One ceiling threshold crossed by a charge (80 % or 100 %)."""

    budget: str
    limit: int
    used: int
    threshold: int  # 80 or 100 (percent)


@dataclass(frozen=True)
class ChargeResult:
    usage: dict[str, Any]
    alerts: tuple[BudgetAlert, ...]


def validate_limit(value: Any, field: str) -> Optional[int]:
    """Normalise one ceiling: None = unlimited, else int in [1, MAX]."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer or null")
    if not 1 <= value <= MAX_DAILY_LIMIT:
        raise ValueError(f"{field} must be between 1 and {MAX_DAILY_LIMIT}")
    return value


def validate_limits(
    daily_call_limit: Any = None,
    daily_write_limit: Any = None,
    daily_pad_limit: Any = None,
) -> dict[str, Optional[int]]:
    return {
        "daily_call_limit": validate_limit(daily_call_limit, "daily_call_limit"),
        "daily_write_limit": validate_limit(daily_write_limit, "daily_write_limit"),
        "daily_pad_limit": validate_limit(daily_pad_limit, "daily_pad_limit"),
    }


def _day_bounds(now: datetime) -> tuple[date, datetime]:
    today = now.date()
    resets_at = datetime.combine(today + timedelta(days=1), time.min, tzinfo=timezone.utc)
    return today, resets_at


def usage_snapshot(row: Any, now: Optional[datetime] = None) -> dict[str, Any]:
    """Read-only usage view of a credential row (stale day reads as 0)."""
    now = now or datetime.now(timezone.utc)
    today, resets_at = _day_bounds(now)
    fresh = getattr(row, "usage_day", None) == today
    snapshot: dict[str, Any] = {"resets_at": resets_at.isoformat()}
    for limit_col, counter_col in BUDGET_DIMENSIONS.values():
        snapshot[limit_col] = getattr(row, limit_col, None)
        snapshot[counter_col] = int(getattr(row, counter_col, 0) or 0) if fresh else 0
    return snapshot


def _alerts_for(
    dimension: str, limit: Optional[int], before: int, after: int
) -> list[BudgetAlert]:
    if limit is None or after <= before:
        return []
    alerts = []
    warn_at = math.ceil(limit * ALERT_THRESHOLD)
    if before < warn_at <= after:
        alerts.append(BudgetAlert(dimension, limit, after, 80))
    if before < limit <= after:
        alerts.append(BudgetAlert(dimension, limit, after, 100))
    return alerts


async def charge(
    session: AsyncSession,
    model: Any,
    key_id: UUID,
    *,
    calls: int = 1,
    writes: int = 0,
    pads: int = 0,
    now: Optional[datetime] = None,
) -> ChargeResult:
    """Atomically charge one use of a credential against its budgets.

    Raises BudgetExceeded (nothing incremented) when a ceiling would be
    crossed, KeyError when the credential row no longer exists. The
    caller owns the transaction/commit so the charge, its audit event
    and any alert notification land together.
    """
    increments = {"calls": calls, "writes": writes, "pads": pads}
    if any(not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in increments.values()):
        raise ValueError("budget increments must be non-negative integers")
    now = now or datetime.now(timezone.utc)
    today, resets_at = _day_bounds(now)

    usage_day = model.usage_day
    values: dict[str, Any] = {"usage_day": today}
    conditions = [model.id == key_id]
    for dimension, (limit_col, counter_col) in BUDGET_DIMENSIONS.items():
        counter = getattr(model, counter_col)
        limit = getattr(model, limit_col)
        current = case((usage_day == today, counter), else_=0)
        increment = increments[dimension]
        values[counter_col] = current + increment
        if increment:
            conditions.append(
                (limit.is_(None)) | (current + increment <= limit)
            )

    returning = [getattr(model, limit_col) for limit_col, _ in BUDGET_DIMENSIONS.values()]
    returning += [getattr(model, counter_col) for _, counter_col in BUDGET_DIMENSIONS.values()]
    stmt = (
        update(model)
        .where(*conditions)
        .values(**values)
        .returning(*returning)
        # The ORM row may already sit in this session's identity map
        # (authentication loaded it); keep it in sync with the charge.
        .execution_options(synchronize_session="fetch")
    )
    row = (await session.execute(stmt)).one_or_none()
    if row is None:
        # Either the ceiling refused the charge or the row vanished.
        # Re-read the ceilings/counters to say exactly which budget bit.
        existing = (
            await session.execute(
                select(
                    model.usage_day,
                    *[getattr(model, limit_col) for limit_col, _ in BUDGET_DIMENSIONS.values()],
                    *[getattr(model, counter_col) for _, counter_col in BUDGET_DIMENSIONS.values()],
                ).where(model.id == key_id)
            )
        ).one_or_none()
        if existing is None:
            raise KeyError(str(key_id))
        fresh = existing[0] == today
        limits = existing[1:4]
        counters = existing[4:7]
        for index, dimension in enumerate(BUDGET_DIMENSIONS):
            limit = limits[index]
            used = int(counters[index] or 0) if fresh else 0
            if limit is not None and increments[dimension] and used + increments[dimension] > limit:
                raise BudgetExceeded(dimension, int(limit), used, resets_at)
        # Lost a race with a concurrent day rollover/edit: refuse
        # explicitly rather than letting the call through uncharged.
        raise BudgetExceeded("calls", int(limits[0] or 0), int(counters[0] or 0) if fresh else 0, resets_at)

    limits = row[0:3]
    counters = row[3:6]
    usage: dict[str, Any] = {"resets_at": resets_at.isoformat()}
    alerts: list[BudgetAlert] = []
    for index, dimension in enumerate(BUDGET_DIMENSIONS):
        limit_col, counter_col = BUDGET_DIMENSIONS[dimension]
        limit = limits[index]
        after = int(counters[index] or 0)
        usage[limit_col] = limit
        usage[counter_col] = after
        alerts.extend(_alerts_for(dimension, limit, after - increments[dimension], after))
    return ChargeResult(usage=usage, alerts=tuple(alerts))



async def queue_budget_alerts(
    session: AsyncSession,
    *,
    owner_id: UUID,
    key_name: str,
    key_kind: str,
    alerts: tuple[BudgetAlert, ...],
) -> list:
    """Queue one in-app notification per crossed threshold (#262).

    Runs inside the caller's transaction; the caller publishes the
    returned rows after commit (application.notifications.publish_many).
    ``key_kind`` is "mcp" or "api" so the UI can point at the right
    Settings section.
    """
    if not alerts:
        return []
    from application.notifications import notify

    rows = []
    for alert in alerts:
        rows.append(await notify(
            session,
            user_id=owner_id,
            type_="key_budget",
            actor_user_id=owner_id,
            actor_type="system",
            payload={
                "key_name": key_name,
                "key_kind": key_kind,
                "budget": alert.budget,
                "limit": alert.limit,
                "used": alert.used,
                "threshold": alert.threshold,
            },
        ))
    return rows
