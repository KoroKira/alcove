"""Run with the backend venv. Synthetic SQLite trash and in-memory candidate index."""
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from sqlalchemy import create_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/backend"))
from application.pads import PadQueryService
from routers.pad_router import get_backlinks, list_trashed_pads
from routers.users_router import folder_page


class SQLiteSession:
    def __init__(self, conn):
        self.conn = conn

    async def execute(self, stmt):
        return self.conn.execute(stmt)


async def compare(size, name, key, fetch):
    async def measure(limit):
        start = perf_counter()
        result = await fetch(limit, None)
        length = len(json.dumps(result, separators=(",", ":")).encode())
        return result, length, round((perf_counter() - start) * 1000, 2)

    full, before, ms = await measure(None)
    part, after, elapsed = await measure(100)
    print(size, name, before, ms, after, elapsed, flush=True)
    items = []
    while True:
        items.extend(part[key])
        if not part["has_more"]:
            break
        assert part["next_cursor"] and len(part[key]) == 100
        part = await fetch(100, part["next_cursor"])
    assert items == full[key] and part["total"] == len(items) == full["total"]


async def run(size):
    user = SimpleNamespace(id=UUID(int=0))
    with create_engine("sqlite://").begin() as conn:
        conn.execution_options(schema_translate_map={"pad_ws": None})
        conn.exec_driver_sql("CREATE TABLE pads (id TEXT, owner_id TEXT, display_name TEXT, pad_type TEXT, deleted_at DATETIME)")
        conn.exec_driver_sql("CREATE INDEX trash ON pads(owner_id, deleted_at, id)")
        conn.exec_driver_sql("INSERT INTO pads VALUES (?, ?, ?, 'document', '2026-01-01 00:00:00.000000')",
                             [(UUID(int=i).hex, user.id.hex, str(i)) for i in range(1, size + 1)])
        await compare(size, "trash", "pads", lambda limit, cursor:
                      list_trashed_pads(user, SQLiteSession(conn), limit=limit, cursor=cursor))

    names = [f"F{i:06}" for i in range(size)]

    async def folders(limit, cursor):
        return folder_page(names, user.id, limit, cursor)

    await compare(size, "folders", "folders", folders)

    stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [dict(id=UUID(int=i + 1), created_at=stamp, display_name=str(i),
                 pad_type="document", wikilinks=["ſKı"]) for i in range(size)]

    class Candidates(PadQueryService):
        async def get_readable_display_name(self, *args):
            return "ski"

        async def list_backlink_candidate_rows(self, *args, after, batch_size):
            start = after[1].int if after else 0
            return rows[start:start + batch_size] if batch_size else rows

    with patch("application.pads.PadQueryService", Candidates):
        for density in ("dense", "sparse"):
            if density == "sparse":
                for i, row in enumerate(rows):
                    if i not in (0, size // 2, size - 1):
                        row["wikilinks"] = ["other"]
            await compare(size, density, "backlinks", lambda limit, cursor:
                          get_backlinks(UUID(int=size + 1), user, None, limit, cursor))


if __name__ == "__main__":
    print("N list legacy_bytes legacy_ms page_bytes page_ms")
    for n in (10_000, 100_000):
        asyncio.run(run(n))
