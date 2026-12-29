"""Extractive rolling week, with one preceding week for comparison only."""
import re
from datetime import timedelta
from uuid import uuid5

from sqlalchemy import select, Text, cast, func

from application.pad_verification import verification_status
from services.field_conflict import conflict
from database.models.audit_event_model import AuditEventStore as Event
from database.models.pad_model import PadStore as Pad

WINDOW = 24
ITEMS = 6
CARDS = 3
RESOURCE = "weekly_debrief"


async def enabled(session, owner):
    return await session.scalar(select(Event.action).where(
        Event.actor_user_id == owner, Event.resource_type == RESOURCE,
        Event.resource_id == owner,
    ).order_by(Event.created_at.desc(), Event.id.desc()).limit(1)) == "enable"


async def notes(session, owner, start, end, now):
    # Limit on the owner/update index before inspecting any document bodies.
    ids = select(Pad.id).where(
        Pad.owner_id == owner, Pad.deleted_at.is_(None),
        Pad.updated_at >= start, Pad.updated_at < end,
    ).order_by(Pad.updated_at.desc(), Pad.id.desc()).limit(WINDOW).subquery()
    rows = await session.execute(select(
        Pad.id, Pad.display_name, Pad.data, Pad.workspace_id, Pad.verified_at,
        Pad.verification_stale_at, Pad.verification_expires_at,
    ).join(ids, ids.c.id == Pad.id).where(
        Pad.owner_id == owner, Pad.pad_type == "document", Pad.is_scratch.is_(False),
        Pad.sharing_policy == "private", func.length(cast(Pad.data, Text)) <= 64000,
    ).order_by(Pad.updated_at.desc(), Pad.id.desc()))
    for p in rows:
        if not isinstance(p.data, dict) or p.data.get("format", "markdown") != "markdown":
            continue
        content = p.data.get("content")
        if not isinstance(content, str):
            continue
        lines = [s.strip() for s in content[:4096].splitlines() if s.strip()]
        if not lines:
            continue
        fact = next((m for line in lines[:20] if
                     (m := re.fullmatch(r"([^:]{1,80}):[ \t]+(.{1,160})", line))), None)
        source = dict(pad=p.id, title=p.display_name, excerpt=fact[0] if fact else lines[0][:240],
                      status=verification_status(p, now))
        yield source, p.workspace_id, fact


async def build(session, owner, now):
    if not await enabled(session, owner):
        return {"enabled": False}
    start = now - timedelta(days=7)
    items, conflicts, cards = [], [], []
    seen = {}
    for lower, upper in [(start, now), (start - timedelta(days=7), start)]:
        async for source, workspace, fact in notes(session, owner, lower, upper, now):
            current = lower == start
            if current:
                items.append(source)
            if fact:
                label, value = (s.strip() for s in fact.groups())
                key = workspace, label.casefold()
                if key in seen and len(conflicts) < 3:
                    other = seen[key]
                    if conflict(other["excerpt"], source["excerpt"]):
                        conflicts.append([other, source])
                if current and label and value:
                    seen.setdefault(key, source)
                if current and label and value and len(cards) < CARDS:
                    token = uuid5(owner, f"{source['pad']}/{source['excerpt']}")
                    cards.append(dict(id=token, source=source, question=label + " ?", answer=value))
            if current and len(items) == ITEMS:
                break
        if not seen:
            break
    decided = set((await session.scalars(select(Event.resource_id).where(
        Event.actor_user_id == owner, Event.resource_type == RESOURCE,
        Event.resource_id.in_([c["id"] for c in cards]),
    ))).all())
    return dict(enabled=True, items=items, conflicts=conflicts,
                cards=[c for c in cards if c["id"] not in decided])
