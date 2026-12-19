"""Pre-warm pad_covers for pads with a dead relative page-image ref.

Covers also fill lazily as dashboard cards are viewed
(services/pad_cover.py); this script lets the operator warm the cache
ahead of time at a chosen rate instead of letting the first dashboard
open fetch many source PDFs at once. Idempotent and resumable: pads
whose cached cover already matches their (source_url, image ref)
fingerprint are skipped without any fetch.

Cost shape (real library, 2026-12-19 aggregates): 4,670 derivable
pads; sampled source PDFs median ~8 MB / mean ~16 MB, so a full
pre-warm downloads on the order of 70 GB from the source host and
stores roughly 50 MB of JPEGs. Warm a first page (--limit 150) or run
slowly (--delay) rather than all at once.

Run inside the backend container / environment, e.g.:
    python3 scripts/backfill-pad-covers.py --dry-run
    python3 scripts/backfill-pad-covers.py --limit 150 --delay 1
"""
import argparse
import asyncio
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "src" / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select  # noqa: E402

from database.database import async_session, engine  # noqa: E402
from database.models.pad_cover_model import PadCoverStore  # noqa: E402
from database.models.pad_model import PadStore  # noqa: E402
from services.pad_cover import (  # noqa: E402
    CoverBusy,
    cover_fingerprint,
    derived_cover_page,
    get_or_create_cover,
)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None,
                        help="stop after this many pads needing a cover")
    parser.add_argument("--delay", type=float, default=1.0,
                        help="seconds to wait between source fetches")
    parser.add_argument("--dry-run", action="store_true",
                        help="only count derivable / cached / missing")
    args = parser.parse_args()

    async with async_session() as session:
        rows = (
            await session.execute(
                select(
                    PadStore.id,
                    PadStore.source_url,
                    PadStore.preview_image_md,
                    PadStore.preview_image_html,
                )
                .where(
                    PadStore.pad_type == "document",
                    PadStore.deleted_at.is_(None),
                    PadStore.preview_image_md.like("%media/%"),
                    PadStore.source_url.like("https://%.pdf%"),
                )
                .order_by(PadStore.created_at)
            )
        ).all()
        cached = {
            row.pad_id: row.source_hash
            for row in (
                await session.execute(
                    select(PadCoverStore.pad_id, PadCoverStore.source_hash)
                )
            ).all()
        }

    derivable = []
    for pad_id, source_url, image_md, image_html in rows:
        candidates = [image_md, image_html]
        if derived_cover_page(candidates, source_url) is None:
            continue
        fingerprint = cover_fingerprint(source_url, candidates)
        derivable.append((pad_id, source_url, candidates, fingerprint))

    missing = [d for d in derivable if cached.get(d[0]) != d[3]]
    print(
        f"derivable={len(derivable)} cached={len(derivable) - len(missing)} "
        f"missing={len(missing)}"
    )
    if args.dry_run:
        await engine.dispose()
        return

    todo = missing[: args.limit] if args.limit else missing
    done = failed = 0
    for index, (pad_id, source_url, candidates, _fp) in enumerate(todo):
        try:
            async with async_session() as session:
                jpeg = await get_or_create_cover(
                    session, pad_id, source_url, candidates
                )
        except CoverBusy:
            jpeg = None
        if jpeg is None:
            failed += 1
        else:
            done += 1
        if (index + 1) % 25 == 0 or index + 1 == len(todo):
            print(f"{index + 1}/{len(todo)} warmed={done} failed={failed}",
                  flush=True)
        if args.delay and index + 1 < len(todo):
            await asyncio.sleep(args.delay)
    print(f"done: warmed={done} failed={failed}")
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
