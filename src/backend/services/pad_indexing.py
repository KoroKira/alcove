"""Server-side semantic indexing, scheduled on every content save.

Browser indexing is manual only (the AI panel's reindex buttons), so a note
typed in the UI and never manually reindexed stayed invisible to chat and
MCP search. Every write path that persists pad content — UI document/data
saves, pad creation with content, agent/API writes — schedules this indexer
instead; exact-word search over the live text covers the seconds before the
embedding lands (and any Ollama outage).

Everything here is best effort and fail-safe:
  * Ollama unavailable -> nothing is written, existing chunks are kept, and
    keyword search still finds the pad;
  * all vectors are computed before the index is replaced, so a pad is never
    left half-indexed;
  * the work never blocks or fails the write that triggered it.
"""
from __future__ import annotations

import asyncio
import logging
import os
from types import SimpleNamespace
from typing import Any, List, Optional
from uuid import UUID

import httpx

from config import OLLAMA_URL

logger = logging.getLogger(__name__)

EMBED_MODEL = os.getenv("RAG_EMBED_MODEL", "nomic-embed-text")
CHUNK_SIZE = 400       # words, same window as the browser indexer (src/frontend/src/lib/rag.ts)
CHUNK_OVERLAP = 60
MAX_CHUNKS = 64        # bounded server work; override with RAG_SERVER_MAX_CHUNKS (max 512)
ENABLED = os.getenv("RAG_SERVER_INDEXING", "true").strip().lower() != "false"
MAX_CONCURRENT_INDEXES = 1  # Ollama shares CPU/RAM with the app and other local-model jobs
_index_semaphore = asyncio.Semaphore(MAX_CONCURRENT_INDEXES)
# UI autosave fires on every typing pause (~800 ms); wait for a quiet window
# so one editing burst costs one embedding pass, not one per pause.
try:
    DEBOUNCE_SECONDS = max(0.0, float(os.getenv("RAG_INDEX_DEBOUNCE_SECONDS", "3")))
except ValueError:
    DEBOUNCE_SECONDS = 3.0

_background: set[asyncio.Task] = set()
_in_flight: dict[UUID, asyncio.Task] = {}
_dirty: set[UUID] = set()


def _max_chunks() -> int:
    """Allow tuning while keeping a hard ceiling on work per pad."""
    try:
        configured = int(os.getenv("RAG_SERVER_MAX_CHUNKS", str(MAX_CHUNKS)))
    except (TypeError, ValueError):
        logger.warning("Invalid RAG_SERVER_MAX_CHUNKS; using %d", MAX_CHUNKS)
        return MAX_CHUNKS
    return max(1, min(configured, 512))


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> List[str]:
    """Word-based sliding window (same size/overlap as the browser's chunkText()),
    without the redundant final chunk that would only repeat the overlap."""
    words = (text or "").split()
    if not words:
        return []
    step = max(1, size - overlap)
    chunks = []
    for start in range(0, len(words), step):
        chunk = " ".join(words[start:start + size])
        if chunk.strip():
            chunks.append(chunk)
        if start + size >= len(words):
            break
    return chunks


async def embed(text: str, client: httpx.AsyncClient) -> Optional[List[float]]:
    try:
        response = await client.post(
            f"{OLLAMA_URL.rstrip('/')}/api/embed", json={"model": EMBED_MODEL, "input": text},
        )
        response.raise_for_status()
        body = response.json()
        vectors = body.get("embeddings")
        if isinstance(vectors, list) and vectors and isinstance(vectors[0], list) and vectors[0]:
            return vectors[0]
        vector = body.get("embedding")
        return vector if isinstance(vector, list) and vector else None
    except Exception as exc:  # network, HTTP error, bad JSON
        logger.info("Server-side embedding unavailable: %s", exc.__class__.__name__)
        return None


async def index_pad(pad_id: UUID, session_factory: Any = None) -> str:
    """(Re)index one pad. Returns "indexed", "cleared", "skipped" or "unavailable"."""
    from database.database import async_session
    from database.models import PadStore
    from database.models.embedding_model import PadEmbedding
    from services.rag_indexer import extract_text_from_pad

    factory = session_factory or async_session
    async with factory() as session:
        pad = await session.get(PadStore, pad_id)
        if pad is None or pad.deleted_at is not None:
            return "skipped"
        text = extract_text_from_pad(SimpleNamespace(pad_type=pad.pad_type, data=pad.data))
        chunks = chunk_text(text)[:_max_chunks()]
        if not chunks:
            await PadEmbedding.delete_for_pad(session, pad_id)
            await session.commit()
            return "cleared"

        vectors = []
        async with httpx.AsyncClient(timeout=20) as client:
            for chunk in chunks:
                vector = await embed(chunk, client)
                if vector is None:
                    return "unavailable"   # keep whatever index already exists
                vectors.append(vector)
        await PadEmbedding.upsert_chunks(
            session, pad_id, [(i, c, v) for i, (c, v) in enumerate(zip(chunks, vectors))],
        )
        await session.commit()
        return "indexed"


def schedule_pad_indexing(pad_id: UUID) -> None:
    """Fire-and-forget reindex; coalesce rewrites and never block the caller."""
    if not ENABLED:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    current = _in_flight.get(pad_id)
    if current is not None and not current.done():
        # A write landed while this pad was being indexed. Re-read the latest
        # DB state once the current pass finishes instead of starting another
        # embedding job for every intermediate edit.
        _dirty.add(pad_id)
        return
    task = loop.create_task(_safe_index_scheduled(pad_id))
    _in_flight[pad_id] = task
    _background.add(task)
    task.add_done_callback(_background.discard)


async def _safe_index_scheduled(pad_id: UUID) -> None:
    task = asyncio.current_task()
    try:
        while True:
            # Debounce: a save landing during the quiet window (marked
            # dirty by schedule_pad_indexing) restarts it, so the pass
            # below reads the final text of the burst.
            while DEBOUNCE_SECONDS > 0:
                _dirty.discard(pad_id)
                await asyncio.sleep(DEBOUNCE_SECONDS)
                if pad_id not in _dirty:
                    break
            _dirty.discard(pad_id)
            async with _index_semaphore:
                await _safe_index(pad_id)
            if pad_id not in _dirty:
                break
    finally:
        _dirty.discard(pad_id)
        if _in_flight.get(pad_id) is task:
            _in_flight.pop(pad_id, None)


async def _safe_index(pad_id: UUID) -> None:
    try:
        await index_pad(pad_id)
    except Exception:
        logger.warning("Server-side indexing failed for pad %s", pad_id, exc_info=True)


BACKFILL_ENABLED = os.getenv("RAG_SERVER_BACKFILL", "true").strip().lower() != "false"
BACKFILL_LIMIT = 500   # pads per start; bounded so a huge import never pins Ollama


async def backfill_unindexed(
    session_factory: Any = None, limit: int = BACKFILL_LIMIT, owner_id: Optional[UUID] = None,
) -> dict:
    """Index live pads that have no semantic chunk at all.

    Pads written before server-side indexing existed (or while Ollama was
    down) were never indexed, so semantic search could not see them. This pass
    only *adds* chunks for those pads: it never touches a pad that already has
    an index, never modifies or deletes a pad, and stops at the first sign
    Ollama is unavailable (the next start retries).
    """
    from sqlalchemy import exists, select
    from database.database import async_session
    from database.models import PadStore
    from database.models.embedding_model import PadEmbedding

    factory = session_factory or async_session
    async with factory() as session:
        stmt = select(PadStore.id).where(
            PadStore.deleted_at.is_(None), ~exists().where(PadEmbedding.pad_id == PadStore.id),
        )
        if owner_id is not None:
            stmt = stmt.where(PadStore.owner_id == owner_id)
        pad_ids = (await session.execute(
            stmt.order_by(PadStore.updated_at.desc()).limit(limit)
        )).scalars().all()
    counts: dict[str, int] = {}
    for pad_id in pad_ids:
        async with _index_semaphore:
            try:
                outcome = await index_pad(pad_id, session_factory=factory)
            except Exception:
                logger.warning("Backfill indexing failed for pad %s", pad_id, exc_info=True)
                outcome = "failed"
        counts[outcome] = counts.get(outcome, 0) + 1
        if outcome == "unavailable":
            break
    if pad_ids:
        logger.info("Semantic index backfill: %s", counts)
    return counts


def schedule_backfill() -> None:
    """Start the backfill in the background at application start-up."""
    if not (ENABLED and BACKFILL_ENABLED):
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def _run() -> None:
        await asyncio.sleep(15)   # let the app become healthy first
        try:
            await backfill_unindexed()
        except Exception:
            logger.warning("Semantic index backfill aborted", exc_info=True)

    task = loop.create_task(_run())
    _background.add(task)
    task.add_done_callback(_background.discard)
