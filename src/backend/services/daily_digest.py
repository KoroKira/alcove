"""Morning digest: due cards + dormant folders resurfacing.

The resurfacing half of the capture loop (Recall gap): what is due
today, and which folders have been asleep long enough to be worth
another look. Shared by the dashboard (GET /api/review/digest) and
the read-only MCP ``daily_digest`` tool so an agent's morning nudge
and the app always agree.

Deliberately no streak, no overdue shaming, no score: counts and
dates only. Ignoring the digest costs nothing — dormant folders
rotate deterministically by day, so the same three never stare at
the user every morning until touched.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.flashcard_model import FlashcardStore
from database.models.pad_model import PadStore

# A folder untouched for two weeks is asleep, not dead. Shorter and
# the digest nags about work in progress; longer and nothing resurfaces.
DORMANT_DAYS = 14
# Sample pads shown per dormant folder (most recently touched first:
# the likeliest re-entry point).
_PADS_PER_FOLDER = 3


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def build_daily_digest(
    session: AsyncSession,
    owner_id: UUID,
    today_day: int,
    *,
    now: Optional[datetime] = None,
    card_limit: int = 5,
    folder_limit: int = 3,
    dormant_days: int = DORMANT_DAYS,
    workspace_id: Optional[UUID] = None,
) -> Dict[str, Any]:
    """Read-only digest for one owner. ``today_day`` is the FSRS
    day-index (client-local, like the review queue); ``now`` anchors
    folder dormancy and defaults to UTC now."""
    moment = _aware(now) or datetime.now(timezone.utc)

    cards = (await session.execute(
        select(
            FlashcardStore.question, FlashcardStore.pad_id,
            FlashcardStore.pad_title, FlashcardStore.due_day,
            FlashcardStore.state,
        )
        .where(
            FlashcardStore.owner_id == owner_id,
            # Bound credential (#62 strict): only cards whose source
            # pad lives in the bound workspace.
            *([FlashcardStore.pad_id.in_(
                select(PadStore.id).where(PadStore.workspace_id == workspace_id)
            )] if workspace_id is not None else []),
        )
        .order_by(FlashcardStore.due_day, FlashcardStore.created_at)
    )).all()
    due = [c for c in cards if c.due_day <= today_day]
    review = {
        "total": len(cards),
        "due_today": len(due),
        "due_this_week": sum(
            1 for c in cards if today_day < c.due_day <= today_day + 7
        ),
        "next_due_day": cards[0].due_day if cards else None,
        "due_cards": [
            {
                "question": c.question,
                "pad_id": str(c.pad_id) if c.pad_id else None,
                "pad_title": c.pad_title,
                "due_day": c.due_day,
                "overdue_days": max(0, today_day - c.due_day),
                "state": c.state,
            }
            for c in due[:card_limit]
        ],
    }

    pads = (await session.execute(
        select(
            PadStore.id, PadStore.display_name, PadStore.pad_type,
            PadStore.folder, PadStore.updated_at,
        )
        .where(
            PadStore.owner_id == owner_id,
            PadStore.deleted_at.is_(None),
            PadStore.is_scratch.is_not(True),
            PadStore.folder.is_not(None),
            PadStore.folder != "",
            *([PadStore.workspace_id == workspace_id]
              if workspace_id is not None else []),
        )
        .order_by(PadStore.updated_at.desc())
        .limit(20000)
    )).all()

    by_folder: Dict[str, List[Any]] = defaultdict(list)
    for pad in pads:
        if _aware(pad.updated_at) is not None:
            by_folder[pad.folder].append(pad)

    cutoff = moment - timedelta(days=dormant_days)
    dormant = []
    for folder, members in by_folder.items():
        # members are newest-first; the folder sleeps since its
        # most recent touch, however old the rest is.
        last_touched = _aware(members[0].updated_at)
        if last_touched is None or last_touched > cutoff:
            continue
        dormant.append({
            "folder": folder,
            "pad_count": len(members),
            "last_touched_at": last_touched.isoformat(),
            "days_dormant": (moment - last_touched).days,
            "pads": [
                {
                    "pad_id": str(p.id),
                    "title": p.display_name,
                    "pad_type": p.pad_type,
                    "updated_at": _aware(p.updated_at).isoformat(),
                }
                for p in members[:_PADS_PER_FOLDER]
            ],
        })
    # Longest asleep first, then a deterministic daily rotation so a
    # folder the user keeps skipping yields its slot to the next one
    # instead of becoming a guilt fixture.
    dormant.sort(key=lambda f: (f["last_touched_at"], f["folder"]))
    if dormant and folder_limit < len(dormant):
        start = today_day % len(dormant)
        dormant = dormant[start:] + dormant[:start]

    return {
        "today": today_day,
        "generated_at": moment.isoformat(),
        "review": review,
        "dormant_folders": dormant[:folder_limit],
        "dormant_folder_count": len(dormant),
    }
