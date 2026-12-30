"""Library health summary (#530): read-only, owner-only, bounded.

One screen of counters over the caller's *own* live pads: totals,
unfiled pads, untagged pads, probable duplicate tags (same name once
case/accents/spaces are normalised), probable duplicate titles,
expired verifications (#465) and the biggest folders. Every query is
filtered on ``owner_id`` (a stranger gets zeros, never another user's
data), every list is capped at ``MAX_ITEMS`` and the tag scan reads at
most ``MAX_DISTINCT_TAGS`` distinct names. Nothing is written.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from application.pad_verification import verification_condition
from database.models.pad_model import PadStore

MAX_ITEMS = 20
MAX_DISTINCT_TAGS = 5000
_SPACES = re.compile(r"\s+")


def normalize_name(value: Optional[str]) -> str:
    """Casefold, strip accents, drop '#', ignore spaces entirely.

    ICAM == icam == Ícam, and "Fab Lab" == "fablab" (QA refusal #530:
    collapsing spaces was not enough, a removed space must not split
    a probable-duplicate group).
    """
    text = unicodedata.normalize("NFKD", (value or "").strip().lstrip("#"))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return _SPACES.sub("", text).casefold()


def duplicate_tag_groups(tag_counts: list[tuple[str, int]]) -> list[dict]:
    """Groups of >= 2 distinct spellings sharing a normalised name."""
    groups: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for tag, count in tag_counts:
        key = normalize_name(tag)
        if key:
            groups[key].append((tag, count))
    result = [
        {
            "key": key,
            "tags": [{"tag": t, "count": c} for t, c in sorted(items, key=lambda x: (-x[1], x[0]))],
            "pad_count": sum(c for _, c in items),
        }
        for key, items in groups.items()
        if len(items) > 1
    ]
    result.sort(key=lambda g: (-g["pad_count"], g["key"]))
    return result


async def library_health(session: AsyncSession, owner_id: UUID) -> dict:
    live = (PadStore.owner_id == owner_id, PadStore.deleted_at.is_(None))
    no_folder = PadStore.folder.is_(None) | (func.btrim(PadStore.folder) == "")
    no_tag = PadStore.tags.is_(None) | (func.coalesce(func.cardinality(PadStore.tags), 0) == 0)
    now = datetime.now(timezone.utc)
    expired = verification_condition("expired", now)

    totals = (await session.execute(
        select(
            func.count().label("pads"),
            func.count(func.distinct(func.nullif(func.btrim(PadStore.folder), ""))).label("folders"),
            func.count().filter(no_folder).label("unfiled"),
            func.count().filter(no_tag).label("untagged"),
            func.count().filter(expired).label("expired"),
        ).where(*live)
    )).one()

    # Distinct tag names with counts, capped: the normalisation is done in
    # Python on at most MAX_DISTINCT_TAGS rows, never on every pad.
    tag_col = func.unnest(PadStore.tags).label("tag")
    per_pad = select(tag_col).where(*live).subquery()
    tag_rows = (await session.execute(
        select(per_pad.c.tag, func.count().label("n"))
        .group_by(per_pad.c.tag)
        .order_by(func.count().desc(), per_pad.c.tag)
        .limit(MAX_DISTINCT_TAGS + 1)
    )).all()
    tags_truncated = len(tag_rows) > MAX_DISTINCT_TAGS
    all_groups = duplicate_tag_groups([(r.tag, int(r.n)) for r in tag_rows[:MAX_DISTINCT_TAGS]])

    title_key = func.lower(func.regexp_replace(func.btrim(PadStore.display_name), r"\s+", " ", "g"))
    title_rows = (await session.execute(
        select(title_key.label("key"), func.count().label("n"))
        .where(*live, func.btrim(PadStore.display_name) != "")
        .group_by(title_key)
        .having(func.count() > 1)
        .order_by(func.count().desc(), title_key)
        .limit(MAX_ITEMS)
    )).all()

    expired_rows = (await session.execute(
        select(PadStore.id, PadStore.display_name, PadStore.verification_expires_at)
        .where(*live, expired)
        .order_by(PadStore.verification_expires_at.asc(), PadStore.id)
        .limit(MAX_ITEMS)
    )).all()

    folder_name = func.btrim(PadStore.folder)
    folder_rows = (await session.execute(
        select(folder_name.label("folder"), func.count().label("n"))
        .where(*live, ~no_folder)
        .group_by(folder_name)
        .order_by(func.count().desc(), folder_name)
        .limit(MAX_ITEMS)
    )).all()

    return {
        "limit": MAX_ITEMS,
        "pads": int(totals.pads),
        "folders": int(totals.folders),
        "unfiled": int(totals.unfiled),
        "untagged": int(totals.untagged),
        "duplicate_tags": {
            "groups_total": len(all_groups),
            "groups": all_groups[:MAX_ITEMS],
            "truncated": tags_truncated or len(all_groups) > MAX_ITEMS,
        },
        "duplicate_titles": {
            "groups": [{"title": r.key, "count": int(r.n)} for r in title_rows],
            "truncated": len(title_rows) >= MAX_ITEMS,
        },
        "expired_verifications": {
            "total": int(totals.expired),
            "items": [
                {
                    "pad_id": str(r.id),
                    "title": r.display_name,
                    "expired_at": r.verification_expires_at.isoformat() if r.verification_expires_at else None,
                }
                for r in expired_rows
            ],
            "truncated": int(totals.expired) > len(expired_rows),
        },
        "top_folders": {
            "items": [{"folder": r.folder, "count": int(r.n)} for r in folder_rows],
            "truncated": int(totals.folders) > len(folder_rows),
        },
    }
