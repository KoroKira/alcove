"""Backfill attachment search chunks for existing pads (#466).

Indexes embedded PDF/DOCX attachments of pads whose materialized
search_text carries a data-URI marker, in bounded, resumable,
idempotent batches (services.attachment_search
.backfill_attachment_index). Pad content is read, never modified;
extraction is local and capped per pad. Re-running converges to the
same index, so an interrupted run simply resumes with --after.

Run inside the backend container / environment, e.g.:
    python3 scripts/backfill-attachment-search.py --dry-run
    python3 scripts/backfill-attachment-search.py --batch 50 --max-batches 20
"""
import argparse
import asyncio
import sys
from pathlib import Path
from uuid import UUID

BACKEND = Path(__file__).resolve().parents[1] / "src" / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import func, or_, select  # noqa: E402

from database.database import async_session, engine  # noqa: E402
from database.models.pad_model import PadStore  # noqa: E402
from services.attachment_search import (  # noqa: E402
    _BACKFILL_MARKERS,
    backfill_attachment_index,
)


async def remaining(after_id: UUID | None) -> int:
    async with async_session() as session:
        stmt = select(func.count()).select_from(PadStore).where(
            PadStore.deleted_at.is_(None),
            or_(*[PadStore.search_text.like(m) for m in _BACKFILL_MARKERS]),
        )
        if after_id is not None:
            stmt = stmt.where(PadStore.id > after_id)
        return int((await session.execute(stmt)).scalar() or 0)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=int, default=50,
                        help="pads per batch (default 50, max 500)")
    parser.add_argument("--max-batches", type=int, default=1,
                        help="stop after this many batches (default 1)")
    parser.add_argument("--after", type=str, default=None,
                        help="resume after this pad id (printed per batch)")
    parser.add_argument("--dry-run", action="store_true",
                        help="only count candidate pads")
    args = parser.parse_args()
    after_id = UUID(args.after) if args.after else None

    try:
        left = await remaining(after_id)
        print(f"pads with embedded PDF/DOCX attachments: {left}")
        if args.dry_run:
            return
        for _ in range(max(1, args.max_batches)):
            if left <= 0:
                break
            result = await backfill_attachment_index(
                limit=max(1, args.batch), after_id=after_id
            )
            print(f"batch: {result}")
            if not result["next_after_id"]:
                break
            after_id = UUID(result["next_after_id"])
            left = await remaining(after_id)
            print(f"remaining after {after_id}: {left}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
