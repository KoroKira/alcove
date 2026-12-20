"""Backfill pads.content_terms for graph content concepts (#341).

The app already fills 200 pads per start (services.pad_indexing
.backfill_content_terms); this script lets the operator finish a
large library in bounded, resumable batches instead of waiting for
restarts. Only rows with content_terms_computed=false are touched,
each batch commits, and re-running after an interruption resumes
where it stopped. Pad content is read, never modified; extraction
is local and capped per pad (services.content_terms.MAX_SCAN_CHARS).

Run inside the backend container / environment, e.g.:
    python3 scripts/backfill-content-terms.py --dry-run
    python3 scripts/backfill-content-terms.py --batch 200 --max-batches 30
"""
import argparse
import asyncio
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "src" / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import func, select  # noqa: E402

from database.database import async_session, engine  # noqa: E402
from database.models.pad_model import PadStore  # noqa: E402
from services.pad_indexing import backfill_content_terms  # noqa: E402


async def remaining() -> int:
    async with async_session() as session:
        return int((await session.execute(
            select(func.count()).select_from(PadStore).where(
                PadStore.deleted_at.is_(None),
                PadStore.content_terms_computed.is_(False),
            )
        )).scalar() or 0)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=int, default=200,
                        help="pads per committed batch (default 200)")
    parser.add_argument("--max-batches", type=int, default=1,
                        help="stop after this many batches (default 1)")
    parser.add_argument("--dry-run", action="store_true",
                        help="only count pads still missing terms")
    args = parser.parse_args()

    try:
        left = await remaining()
        print(f"pads missing content_terms: {left}")
        if args.dry_run:
            return
        total = 0
        for _ in range(max(1, args.max_batches)):
            if left <= 0:
                break
            result = await backfill_content_terms(limit=max(1, args.batch))
            total += result["computed"]
            left = await remaining()
            print(f"batch done: +{result['computed']} (total {total}), "
                  f"remaining {left}")
            if result["computed"] == 0:
                break
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
