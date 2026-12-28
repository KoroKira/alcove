#!/usr/bin/env python3
"""Bounded verification-filter bench (#465) on disposable PostgreSQL.

Seeds 100,000 pads (1% verified, 1% expired, 1% needs_review, rest
never verified) into a throwaway schema shape mirroring the real
columns + partial index, then times the three filter conditions
exactly as application.pad_verification.verification_condition
builds them, bounded at LIMIT 151 (one dashboard page + probe).
Also proves the staleness trigger: a data write stamps
verification_stale_at, a rename does not.

Measured 2026-12-28 (postgres:16-alpine, node-01): verified
median 1.75 ms, expired 1.00 ms, needs_review 1.82 ms at 100k pads.

Usage: BENCH_PG_DSN=postgresql://postgres:bench@127.0.0.1:55465/postgres \
       python3 scripts/benchmark/bench_pad_verification.py
Requires asyncpg (backend dependency). Never point this at a real
database: it creates schema pad_ws in the target.
"""

import asyncio
import os
import pathlib
import time
import uuid
from datetime import datetime, timedelta, timezone

import asyncpg

CONDS = {
    "verified": (
        "verified_at IS NOT NULL AND (verification_stale_at IS NULL OR "
        "verification_stale_at <= verified_at) AND "
        "(verification_expires_at IS NULL OR verification_expires_at > now())"
    ),
    "expired": (
        "verified_at IS NOT NULL AND (verification_stale_at IS NULL OR "
        "verification_stale_at <= verified_at) AND "
        "verification_expires_at IS NOT NULL AND "
        "verification_expires_at <= now()"
    ),
    "needs_review": (
        "verified_at IS NOT NULL AND verification_stale_at IS NOT NULL "
        "AND verification_stale_at > verified_at"
    ),
}


async def main() -> None:
    dsn = os.environ["BENCH_PG_DSN"]
    conn = await asyncpg.connect(dsn)
    await conn.execute("CREATE SCHEMA pad_ws")
    await conn.execute("CREATE TABLE pad_ws.users (id uuid PRIMARY KEY)")
    await conn.execute(
        """CREATE TABLE pad_ws.pads (
            id uuid PRIMARY KEY, owner_id uuid, display_name text,
            data jsonb, verified_by_id uuid, verified_by_name text,
            verified_at timestamptz, verification_expires_at timestamptz,
            verified_version_id uuid, verification_stale_at timestamptz,
            deleted_at timestamptz, updated_at timestamptz)"""
    )
    await conn.execute(
        """CREATE INDEX ix_pads_verification_expiry
           ON pad_ws.pads (verification_expires_at, verified_at)
           WHERE verified_at IS NOT NULL"""
    )
    now = datetime.now(timezone.utc)
    owner = uuid.uuid4()
    rows = []
    for i in range(100_000):
        verified_at = expires = stale = None
        if i % 100 == 0:
            verified_at, expires = now - timedelta(days=1), now + timedelta(days=89)
        elif i % 100 == 1:
            verified_at, expires = now - timedelta(days=91), now - timedelta(days=1)
        elif i % 100 == 2:
            verified_at, expires = now - timedelta(days=5), now + timedelta(days=85)
            stale = now - timedelta(hours=1)
        rows.append((uuid.uuid4(), owner, f"pad {i}", '{"content":"x"}',
                     verified_at, expires, stale, now))
    await conn.copy_records_to_table(
        "pads", schema_name="pad_ws",
        columns=["id", "owner_id", "display_name", "data", "verified_at",
                 "verification_expires_at", "verification_stale_at",
                 "updated_at"],
        records=rows,
    )
    await conn.execute("ANALYZE pad_ws.pads")
    for name, cond in CONDS.items():
        query = (
            "SELECT id FROM pad_ws.pads WHERE owner_id=$1 "
            f"AND deleted_at IS NULL AND ({cond}) "
            "ORDER BY updated_at DESC, id DESC LIMIT 151"
        )
        times = []
        got = []
        for _ in range(20):
            start = time.perf_counter()
            got = await conn.fetch(query, owner)
            times.append((time.perf_counter() - start) * 1000)
        times.sort()
        print(f"{name}: rows={len(got)} median={times[10]:.2f}ms "
              f"p95={times[18]:.2f}ms")

    migration = (
        pathlib.Path(__file__).resolve().parents[2]
        / "src/backend/migrations/versions/f465c0ffee021_pad_verification.py"
    )
    function_sql = migration.read_text().split(
        '_FUNCTION_SQL = r"""')[1].split('"""')[0]
    await conn.execute(function_sql)
    await conn.execute(
        "CREATE TRIGGER pads_verification_stale BEFORE UPDATE OF data "
        "ON pad_ws.pads FOR EACH ROW "
        "EXECUTE FUNCTION pad_ws.pads_verification_stale()"
    )
    await conn.execute(
        "UPDATE pad_ws.pads SET data='{\"content\":\"y\"}' WHERE id=$1",
        rows[0][0],
    )
    stale = await conn.fetchval(
        "SELECT verification_stale_at FROM pad_ws.pads WHERE id=$1",
        rows[0][0],
    )
    print("trigger stale stamped:", stale is not None)
    await conn.execute(
        "UPDATE pad_ws.pads SET display_name='renamed' WHERE id=$1",
        rows[100][0],
    )
    stale = await conn.fetchval(
        "SELECT verification_stale_at FROM pad_ws.pads WHERE id=$1",
        rows[100][0],
    )
    print("rename does not stale:", stale is None)
    await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
