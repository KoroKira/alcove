"""Backfill pad_embeddings.embedding_vec from the JSONB embedding column.

Idempotent and resumable: only NULL embedding_vec rows with a 768-dim JSONB
vector are touched, in short batches so no long lock is held. Safe to run
repeatedly, including after dual-write is live. Run after the pgvector
image + Alembic migration a1b2c3d4e5f6, before flipping RAG_PGVECTOR.
"""
import asyncio
import sys
from pathlib import Path

from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1] / "src" / "backend"
sys.path.insert(0, str(BACKEND))

from database.database import engine  # noqa: E402

BATCH = 1000
UPDATE = text(
    """
    UPDATE pad_ws.pad_embeddings
    SET embedding_vec = embedding::text::vector
    WHERE id IN (
        SELECT id FROM pad_ws.pad_embeddings
        WHERE embedding_vec IS NULL
          AND jsonb_typeof(embedding) = 'array'
          AND jsonb_array_length(embedding) = 768
        LIMIT :batch
    )
    """
)


async def main() -> None:
    total = 0
    while True:
        async with engine.begin() as conn:
            result = await conn.execute(UPDATE, {"batch": BATCH})
        done = result.rowcount or 0
        total += done
        print(f"backfilled {total} rows", flush=True)
        if done < BATCH:
            break
    async with engine.connect() as conn:
        remaining = (await conn.execute(text(
            "SELECT count(*) FROM pad_ws.pad_embeddings WHERE embedding_vec IS NULL"
        ))).scalar_one()
    print(f"done: {total} backfilled, {remaining} rows still without vector "
          "(wrong dimension or not yet re-indexed)")
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
