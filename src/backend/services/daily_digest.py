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

Bounded at any library size: card counts are aggregated in SQL and
only the displayed due cards circulate; dormant folders are grouped
in SQL (exact count, exact pad_count, daily rotation window fetched
by OFFSET/LIMIT) and only the sample pads of the folders actually
shown are read. Legacy loaded every card without LIMIT and the
20,000 most recently touched pads, counting in Python — transfer
proportional to the deck, and dormant folders (the oldest pads)
silently truncated first past 20,000 foldered pads.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.flashcard_model import FlashcardStore
from database.models.pad_model import PadStore
from services.stale_knowledge import stale_queue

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
    stale_offset: int = 0,
) -> Dict[str, Any]:
    """Read-only digest for one owner. ``today_day`` is the FSRS
    day-index (client-local, like the review queue); ``now`` anchors
    folder dormancy and defaults to UTC now."""
    moment = _aware(now) or datetime.now(timezone.utc)
    card_limit = max(1, min(50, int(card_limit)))
    folder_limit = max(1, min(10, int(folder_limit)))

    card_conditions = [
        FlashcardStore.owner_id == owner_id,
        # Bound credential (#62 strict): only cards whose source
        # pad lives in the bound workspace.
        *([FlashcardStore.pad_id.in_(
            select(PadStore.id).where(PadStore.workspace_id == workspace_id)
        )] if workspace_id is not None else []),
    ]
    stats = (await session.execute(
        select(
            func.count().label("total"),
            func.count().filter(
                FlashcardStore.due_day <= today_day
            ).label("due_today"),
            func.count().filter(
                FlashcardStore.due_day > today_day,
                FlashcardStore.due_day <= today_day + 7,
            ).label("due_this_week"),
            func.min(FlashcardStore.due_day).label("next_due_day"),
        ).where(*card_conditions)
    )).one()
    due_rows = (await session.execute(
        select(
            FlashcardStore.question, FlashcardStore.pad_id,
            FlashcardStore.pad_title, FlashcardStore.due_day,
            FlashcardStore.state,
        )
        .where(*card_conditions, FlashcardStore.due_day <= today_day)
        .order_by(FlashcardStore.due_day, FlashcardStore.created_at)
        .limit(card_limit)
    )).all()
    due_today = int(stats.due_today)
    review = {
        "total": int(stats.total),
        "due_today": due_today,
        "due_this_week": int(stats.due_this_week),
        "next_due_day": stats.next_due_day,
        "due_cards": [
            {
                "question": c.question,
                "pad_id": str(c.pad_id) if c.pad_id else None,
                "pad_title": c.pad_title,
                "due_day": c.due_day,
                "overdue_days": max(0, today_day - c.due_day),
                "state": c.state,
            }
            for c in due_rows
        ],
        "due_cards_truncated": due_today > len(due_rows),
    }

    pad_conditions = [
        PadStore.owner_id == owner_id,
        PadStore.deleted_at.is_(None),
        PadStore.is_scratch.is_not(True),
        PadStore.folder.is_not(None),
        PadStore.folder != "",
        # Legacy grouped only pads with a touch date; a folder of
        # undated pads never resurfaces and its pads never count.
        PadStore.updated_at.is_not(None),
        *([PadStore.workspace_id == workspace_id]
          if workspace_id is not None else []),
    ]
    cutoff = moment - timedelta(days=dormant_days)
    # A folder sleeps since its most recent touch, however old the
    # rest is: dormant when max(updated_at) <= cutoff. Longest asleep
    # first, folder name as the deterministic tiebreak (legacy sort).
    last_touched = func.max(PadStore.updated_at)
    dormant_groups = (
        select(
            PadStore.folder.label("folder"),
            func.count().label("pad_count"),
            last_touched.label("last_touched_at"),
        )
        .where(*pad_conditions)
        .group_by(PadStore.folder)
        .having(last_touched <= cutoff)
    )
    dormant_count = int((await session.execute(
        select(func.count()).select_from(dormant_groups.subquery())
    )).scalar_one())

    # Deterministic daily rotation so a folder the user keeps
    # skipping yields its slot to the next one instead of becoming a
    # guilt fixture. Only the rotated window is fetched: at most
    # folder_limit folder rows, wrapping around the end if needed.
    shown: List[Any] = []
    if dormant_count:
        ordered = dormant_groups.order_by(
            last_touched, PadStore.folder
        )
        start = today_day % dormant_count if folder_limit < dormant_count else 0
        shown = (await session.execute(
            ordered.offset(start).limit(folder_limit)
        )).all()
        if len(shown) < folder_limit and start:
            shown = shown + (await session.execute(
                ordered.limit(folder_limit - len(shown))
            )).all()

    dormant = []
    for group in shown:
        touched = _aware(group.last_touched_at)
        samples = (await session.execute(
            select(
                PadStore.id, PadStore.display_name, PadStore.pad_type,
                PadStore.updated_at,
            )
            .where(*pad_conditions, PadStore.folder == group.folder)
            .order_by(PadStore.updated_at.desc())
            .limit(_PADS_PER_FOLDER)
        )).all()
        dormant.append({
            "folder": group.folder,
            "pad_count": int(group.pad_count),
            "last_touched_at": touched.isoformat(),
            "days_dormant": (moment - touched).days,
            "pads": [
                {
                    "pad_id": str(p.id),
                    "title": p.display_name,
                    "pad_type": p.pad_type,
                    "updated_at": _aware(p.updated_at).isoformat(),
                }
                for p in samples
            ],
        })

    return {
        "stale_knowledge": await stale_queue(
            session, owner_id, workspace_id=workspace_id, now=moment, offset=stale_offset,
        ),
        "today": today_day,
        "generated_at": moment.isoformat(),
        "review": review,
        "dormant_folders": dormant,
        "dormant_folder_count": dormant_count,
        "dormant_folders_truncated": dormant_count > len(dormant),
    }
