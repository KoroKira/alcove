"""Owner-only review candidates. No pad bodies or remote URL checks."""
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from application.pad_verification import verification_condition
from database.models.audit_event_model import AuditEventStore as Event
from database.models.pad_model import PadStore as Pad

OLD_DAYS = 90
SNOOZE_DAYS = 7
SNOOZE_ACTION = "pad.review_snoozed"


def candidates(owner_id, now, workspace_id=None):
    expired = verification_condition("expired", now)
    old = Pad.verified_at.is_(None) & (Pad.updated_at <= now - timedelta(days=OLD_DAYS))
    # A fixed-duration snooze is itself a dated application event. Keep
    # the anti-join in SQL and never touch the pad's modification date.
    snoozed = select(Event.id).where(
        Event.actor_user_id == owner_id, Event.resource_type == "pad",
        Event.resource_id == Pad.id, Event.action == SNOOZE_ACTION,
        Event.created_at > now - timedelta(days=SNOOZE_DAYS),
    ).exists()
    query = select(
        Pad.id, Pad.display_name,
        case((expired, "expired"), else_="unverified").label("reason"),
        case((expired, Pad.verification_expires_at), else_=Pad.updated_at).label("since"),
    ).where(
        Pad.owner_id == owner_id, Pad.deleted_at.is_(None), Pad.is_scratch.is_(False),
        expired | old, ~snoozed,
    )
    if workspace_id is not None:
        query = query.where(Pad.workspace_id == workspace_id)
    return query


async def stale_queue(session: AsyncSession, owner_id: UUID, *, offset=0,
                      workspace_id=None, now: datetime | None = None):
    source = candidates(owner_id, now or datetime.now(timezone.utc), workspace_id).subquery()
    counts = (await session.execute(select(
        func.count().filter(source.c.reason == "expired").label("expired"),
        func.count().filter(source.c.reason == "unverified").label("unverified"),
    ))).one()
    rows = (await session.execute(
        select(source).order_by(source.c.since, source.c.id).offset(offset).limit(3)
    )).all()
    return {
        "expired": counts.expired, "unverified": counts.unverified,
        "old_days": OLD_DAYS, "snooze_days": SNOOZE_DAYS, "offset": offset,
        "items": [{"pad_id": str(r.id), "title": r.display_name,
                   "reason": r.reason, "since": r.since.isoformat()} for r in rows],
    }
