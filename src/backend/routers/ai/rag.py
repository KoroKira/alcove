"""RAG endpoints — Phase 3C: chunking + embedding moved to the browser.

The server now only stores the vectors and does the pure-math KNN so it can
scope embeddings by owner in a single DB query. The client:

  1. GETs /rag/indexable-text/{pad_id} to obtain the text extract
     (server knows how to pull it out of both document and canvas pads).
  2. Chunks + embeds locally via its own Ollama.
  3. POSTs /rag/index-chunks to persist {chunk_text, embedding} rows.

For search:

  1. Client embeds the query locally.
  2. POSTs /rag/knn with the query vector.
  3. Server returns owner-scoped top-k chunks.

`/related-pads` never needed Ollama (pure cosine over existing
embeddings); since the 2026-12-19 prod OOM it ranks through bounded
pgvector KNN per target chunk instead of loading every chunk's
embedding into the app process (see the related-pads section). The
old streaming index-all and rag-chat endpoints were deleted; the
client orchestrates their loop now."""

import base64
import binascii
import json
import logging
import math
from datetime import datetime
from uuid import UUID
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import and_ as sa_and, func as sa_func, or_ as sa_or
from sqlalchemy import select as sa_select
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import UserSession, require_auth
from database.database import get_session
from database.models.pad_model import PadStore
from database.models.embedding_model import PadEmbedding
from application.errors import ResourceNotFoundError
from application.pads import PadQueryService, not_sync_block_condition
from application.workspaces import resolve_workspace_scope

from database.models.embedding_model import EMBEDDING_DIM, valid_vector
from error_logging import log_best_effort_failure
from services.rag_indexer import extract_text_from_pad


logger = logging.getLogger(__name__)

router = APIRouter()


async def _workspace_scope(session, user_id, workspace_id):
    """#62 lot 2: optional workspace scope; non-member = 404."""
    try:
        return await resolve_workspace_scope(session, user_id, workspace_id)
    except ResourceNotFoundError:
        raise HTTPException(404, "Workspace not found") from None


# ── Text extract (server → client, so the client can chunk+embed) ──────────

@router.get("/rag/indexable-text/{pad_id}")
async def indexable_text(
    pad_id: str,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Return the raw searchable text of a pad. The client uses it to build
    chunks + embeddings locally. Owner-scoped."""
    try:
        pid = UUID(pad_id)
    except Exception:
        raise HTTPException(400, "invalid pad_id")
    # One pad, one row: this used to load the full ``data`` of every
    # readable pad to find a single one (same ~6.4 s detoast measured
    # 2026-12-19 as graph/backlinks). readable_filter is the exact
    # boundary the listing applied, so the 404 semantics are unchanged.
    pad = (await session.execute(
        sa_select(PadStore).where(
            PadStore.id == pid,
            PadQueryService.readable_filter(user.id),
            not_sync_block_condition(),
        )
    )).scalar_one_or_none()
    if not pad:
        raise HTTPException(404, "Pad not found")
    return {
        "pad_id": str(pad.id),
        "display_name": pad.display_name,
        "text": extract_text_from_pad(pad),
    }


# Indexable-list page bounds (2026-12-19 robustness lot). The
# endpoint used to return every readable pad's extracted text in
# one JSON body (1.39 GB on the real 5,320-pad library), loaded
# whole into RAM on both sides. It now pages by cursor over
# (created_at, id) -- the legacy listing order -- with a page
# bounded by pad count AND extracted-text bytes (a page always
# holds at least one pad, however large). The response keeps the
# legacy {"pads": [...]} shape and adds "next_cursor" (null on
# the last page) and "total" (readable pad count, for progress);
# the frontend reindex loop follows next_cursor until null.
INDEXABLE_PAGE_DEFAULT_LIMIT = 50
INDEXABLE_PAGE_MAX_LIMIT = 200
INDEXABLE_PAGE_MAX_TEXT_BYTES = 8 * 1024 * 1024
_INDEXABLE_FETCH_BATCH = 5


def _encode_indexable_cursor(created_at, pad_id) -> str:
    raw = json.dumps(
        [created_at.isoformat() if created_at else None, str(pad_id)]
    ).encode()
    return base64.urlsafe_b64encode(raw).decode()


def _decode_indexable_cursor(cursor: str):
    try:
        created_raw, pad_raw = json.loads(
            base64.urlsafe_b64decode(cursor.encode())
        )
        created_at = (
            datetime.fromisoformat(created_raw) if created_raw else None
        )
        return created_at, UUID(pad_raw)
    except (ValueError, TypeError, binascii.Error) as exc:
        raise HTTPException(400, "invalid cursor") from exc


@router.get("/rag/indexable-list")
async def indexable_list(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
    cursor: Optional[str] = None,
    limit: int = Query(
        default=INDEXABLE_PAGE_DEFAULT_LIMIT,
        ge=1,
        le=INDEXABLE_PAGE_MAX_LIMIT,
    ),
):
    """One page of the caller's pads with their indexable text.

    Used by the "Réindexer tout" button, which loops on
    ``next_cursor`` until it is null, indexing each page before
    fetching the next -- neither side ever holds the whole
    library. Same readable boundary, order and per-pad shape as
    the legacy unpaginated list.
    """
    scope = await _workspace_scope(session, user.id, workspace_id)
    readable = sa_and(
        PadQueryService.readable_filter(user.id, scope),
        not_sync_block_condition(),
    )
    total = (await session.execute(
        sa_select(sa_func.count()).select_from(PadStore).where(readable)
    )).scalar_one()

    stmt = sa_select(PadStore.id, PadStore.created_at).where(readable)
    if cursor:
        cursor_created, cursor_id = _decode_indexable_cursor(cursor)
        if cursor_created is None:
            stmt = stmt.where(sa_and(
                PadStore.created_at.is_(None), PadStore.id > cursor_id
            ))
        else:
            # PostgreSQL sorts NULL created_at last, so null rows
            # are still ahead of a non-null cursor.
            stmt = stmt.where(sa_or(
                PadStore.created_at > cursor_created,
                sa_and(
                    PadStore.created_at == cursor_created,
                    PadStore.id > cursor_id,
                ),
                PadStore.created_at.is_(None),
            ))
    # One extra id tells whether another page exists, without
    # fetching its text.
    page_rows = (await session.execute(
        stmt.order_by(PadStore.created_at, PadStore.id).limit(limit + 1)
    )).all()
    has_more = len(page_rows) > limit
    page_rows = page_rows[:limit]

    pads = []
    text_bytes = 0
    last_included = None
    for start in range(0, len(page_rows), _INDEXABLE_FETCH_BATCH):
        batch = page_rows[start:start + _INDEXABLE_FETCH_BATCH]
        stores = (await session.execute(
            sa_select(PadStore).where(
                PadStore.id.in_([row.id for row in batch])
            )
        )).scalars().all()
        by_id = {store.id: store for store in stores}
        # Keep row/store pairs aligned even if a pad vanished
        # between the id page and this fetch.
        ordered = [
            (row, by_id[row.id]) for row in batch if row.id in by_id
        ]

        def extract(pairs=ordered):
            return [
                {
                    "pad_id": str(store.id),
                    "display_name": store.display_name,
                    "text": extract_text_from_pad(store),
                }
                for _row, store in pairs
            ]

        entries = await run_in_threadpool(extract)
        for (row, _store), entry in zip(ordered, entries):
            pads.append(entry)
            text_bytes += len(entry["text"].encode("utf-8"))
            last_included = row
            if text_bytes >= INDEXABLE_PAGE_MAX_TEXT_BYTES:
                break
        if text_bytes >= INDEXABLE_PAGE_MAX_TEXT_BYTES:
            break

    next_cursor = None
    if last_included is not None and (
        has_more or len(pads) < len(page_rows)
    ):
        next_cursor = _encode_indexable_cursor(
            last_included.created_at, last_included.id
        )
    return {"pads": pads, "next_cursor": next_cursor, "total": total}


# ── Embedding persistence (client → server) ────────────────────────────────

class ChunkPayload(BaseModel):
    index: int
    text: str = Field(..., max_length=16000)
    embedding: List[float] = Field(..., min_length=1, max_length=8192)


class IndexChunksRequest(BaseModel):
    pad_id: str
    chunks: List[ChunkPayload] = Field(..., max_length=512)


@router.post("/rag/index-chunks")
async def index_chunks(
    body: IndexChunksRequest,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Replace this pad's stored chunks with the client-provided embeddings.
    Owner check enforced against the parent pad — a user can never poison
    another user's index. Empty `chunks` = delete existing embeddings."""
    try:
        pid = UUID(body.pad_id)
    except Exception:
        raise HTTPException(400, "invalid pad_id")
    stmt = sa_select(PadStore.id).where(
        PadStore.id == pid,
        PadStore.owner_id == user.id,
        PadStore.deleted_at.is_(None),
    )
    if (await session.execute(stmt)).scalar_one_or_none() is None:
        raise HTTPException(404, "Pad not found")

    tuples = [(c.index, c.text, c.embedding) for c in body.chunks]
    await PadEmbedding.upsert_chunks(session, pid, tuples)
    await session.commit()
    return {"indexed": len(tuples)}


# ── KNN (client sends embedding, server ranks) ─────────────────────────────

class KnnRequest(BaseModel):
    # Exactly the stored dimension: any other length used to fall
    # through to the legacy path, which loaded every chunk embedding
    # + text of the library into RAM (the related-pads OOM shape).
    # Wrong dimension is a client bug: 422, never a full scan.
    query_embedding: List[float] = Field(
        ..., min_length=EMBEDDING_DIM, max_length=EMBEDDING_DIM
    )
    # Clamped to 1..50 in the endpoint (old clients keep working).
    top_k: int = 5
    # nomic cosines for unrelated French text measure 0.46-0.55; the old
    # 0.3 default fed the chat unrelated sources instead of no source.
    min_score: float = 0.6
    # #62 lot 2: restrict chunks to pads of this workspace (member only).
    workspace_id: Optional[UUID] = None
    # Raw question text: enables the exact-word half of retrieval, which
    # reaches fresh notes whose embedding has not landed yet.
    query: Optional[str] = Field(default=None, max_length=500)


async def _lexical_matches(session, user_id, scope, query: str, *, predicate=None) -> list[dict]:
    """Exact-word matches over indexed chunks AND live pad text.

    The live-text half is what finds a note saved seconds ago: its embedding
    is debounced/running (or Ollama is down), so semantic KNN cannot see it
    yet, but its words are already in the database. A pad must cover at
    least half the query's content terms to count as an exact match.
    """
    from types import SimpleNamespace

    from sqlalchemy import or_

    from services.hybrid_search import accent_regex, excerpt_around, matched_terms, query_terms

    terms = query_terms(query or "")
    if not terms:
        return []
    # pg_trgm needs at least three characters. Keep the full set for
    # coverage, including short words that cannot drive an index probe.
    probes = [t for t in terms if predicate is None or len(t) >= 3]
    if not probes:
        return []
    patterns = [accent_regex(t) for t in probes]
    readable = sa_and(
        PadQueryService.readable_filter(user_id, scope),
        not_sync_block_condition(),
    )
    if predicate is not None:
        readable = sa_and(readable, predicate)
    best: dict = {}

    def consider(pad_id, pad_name, text, title=""):
        hits = set(matched_terms(text, terms)) | set(matched_terms(title or "", terms))
        coverage = len(hits) / len(terms)
        if coverage < 0.5:
            return
        current = best.get(pad_id)
        if current is None or coverage > current["score"]:
            best[pad_id] = {
                "score": round(coverage, 4),
                "pad_id": str(pad_id),
                "pad_name": pad_name,
                "chunk_text": excerpt_around(text, terms) if text else (title or ""),
                "match": "lexical",
            }

    # Chunk half: the accent regex over every chunk was a sequential
    # detoast+regex scan per question (33,969 chunks / 85 M chars on
    # the real library, ~0.35 s one term, ~0.55-0.7 s multi-term,
    # measured 2026-12-19). Prefilter on the materialized folded
    # chunk text (lower(unaccent(chunk_text)), trigram-indexed)
    # with one LIKE per term, keep the accent regex as the exact
    # recheck, and order by ctid: the legacy plan is a seq scan in
    # heap order, so the LIMIT 500 truncation keeps the same rows.
    # The folded LIKE is a superset of the regex only for plain
    # ASCII terms of 3+ chars (trigrams need 3; unaccent folds a
    # few characters, e.g. ß -> ss, that Python fold() keeps), so
    # anything else keeps the legacy scan, as does any
    # unmaterialized row (chunk_text_folded IS NULL, checked through
    # its partial index) and a prefilter that times out (dense
    # trigram candidates; worst case stays the legacy cost plus the
    # bounded attempt).
    from application.pads import execute_rows_with_timeout as _rows_timeout

    def chunk_stmt(indexed):
        from sqlalchemy import text as _sa_text

        stmt = (
            sa_select(PadEmbedding.pad_id, PadEmbedding.chunk_text,
                      PadStore.display_name)
            .join(PadStore, PadStore.id == PadEmbedding.pad_id)
            .where(readable,
                   or_(*[PadEmbedding.chunk_text.op("~*")(p) for p in patterns]))
            .limit(500)
        )
        # Deterministic LIMIT 500 truncation on both paths: heap
        # (ctid) order, the order the legacy seq scan was assumed
        # to feed. Without it a parallel seq scan / join reordering
        # truncates a different 500 rows than the indexed path
        # (observed in CI once the pads table grew). PostgreSQL
        # only: ctid does not exist on SQLite harnesses.
        bind = session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            stmt = stmt.order_by(_sa_text("pad_embeddings.ctid"))
        if indexed:
            stmt = stmt.where(or_(*[
                PadEmbedding.chunk_text_folded.like(
                    "%" + t.replace("\\", "\\\\")
                           .replace("%", "\\%")
                           .replace("_", "\\_") + "%",
                    escape="\\",
                )
                for t in probes
            ]))
        return stmt

    indexable = all(
        len(t) >= 3 and t.isascii() for t in terms
    )
    chunk_rows = None
    if predicate is not None:
        # Filtered chat never retries with the legacy full-text scan.
        chunk_rows = await _rows_timeout(session, chunk_stmt(True), 250) or []
    elif indexable:
        unmaterialized = (await session.execute(
            sa_select(PadEmbedding.pad_id)
            .where(PadEmbedding.chunk_text_folded.is_(None))
            .limit(1)
        )).first()
        if unmaterialized is None:
            chunk_rows = await _rows_timeout(session, chunk_stmt(True), 250)
    if chunk_rows is None:
        chunk_rows = (await session.execute(chunk_stmt(False))).all()
    for row in chunk_rows:
        consider(row.pad_id, row.display_name, row.chunk_text, row.display_name)

    from application.pads import (
        execute_rows_with_timeout,
        live_data_text_condition,
    )

    def pad_stmt(fallback):
        title = sa_func.lower(PadStore.display_name) if predicate is not None else PadStore.display_name
        return (
            sa_select(PadStore.id, PadStore.display_name,
                      PadStore.pad_type, PadStore.data)
            .where(readable, or_(
                live_data_text_condition(
                    probes, fallback=fallback,
                    materialized=not fallback and pad_text_materialized),
                *[title.op("~*")(p) for p in patterns]))
            .order_by(PadStore.updated_at.desc())
            .limit(50)
        )

    # search_text materialization guard, same pattern as the chunk
    # half above: one NULL anywhere keeps the live expression
    # (ix_pads_search_text_null is a partial index, so this stays
    # index-only and instant once backfilled). Without it the indexed
    # attempt re-derives the CASE + jsonb ->> + lower() expression once
    # per accent-variant LIKE for every row -- measured turning this
    # prefilter into a seq scan that blew the 1500 ms timeout on every
    # call on a 6,000-pad synthetic library (#467 perf lot, 2026-12-28).
    pad_text_materialized = predicate is not None or (await session.execute(
        sa_select(PadStore.id)
        .where(PadStore.search_text.is_(None))
        .limit(1)
    )).first() is None

    # Bounded indexed attempt, legacy regex scan as fallback (see
    # live_data_text_condition).
    pad_rows = await execute_rows_with_timeout(session, pad_stmt(False), 1500)
    if pad_rows is None:
        pad_rows = [] if predicate is not None else (await session.execute(pad_stmt(True))).all()
    for row in pad_rows:
        text = extract_text_from_pad(
            SimpleNamespace(pad_type=row.pad_type, data=row.data))
        consider(row.id, row.display_name, text, row.display_name)
    return sorted(best.values(), key=lambda r: -r["score"])


_KNN_MAX_TOP_K = 50
_KNN_FALLBACK_BATCH = 256


def _clamp_knn_top_k(top_k: int) -> int:
    return min(max(top_k, 1), _KNN_MAX_TOP_K)


def _rank_knn_batch(query_embedding, rows):
    """Cosine-score one bounded batch of streamed chunk rows.

    Returns [(score, pad_id, chunk_index, display_name)]; rows whose
    stored embedding is not EMBEDDING_DIM (or is the zero vector)
    are skipped, exactly like the pgvector path skips NULL
    embedding_vec rows. chunk_text is never selected here."""
    qn = math.sqrt(sum(x * x for x in query_embedding))
    if qn == 0:
        return []
    scored = []
    for row in rows:
        emb = row.embedding_vec
        if not valid_vector(emb):
            continue
        rn = math.sqrt(sum(x * x for x in emb))
        if rn == 0:
            continue
        score = sum(x * y for x, y in zip(query_embedding, emb)) / (qn * rn)
        scored.append((score, row.pad_id, row.chunk_index, row.display_name))
    return scored


async def _knn_fallback_streamed(session, user_id, scope, query_embedding, top_k):
    """Exact KNN over streamed embedding_vec batches (bounded memory).

    Fallback of /rag/knn when the pgvector query fails (operator
    error, extension missing, non-PostgreSQL harness): ranking the
    same column in Python keeps the chat's sources instead of a 500.
    Only the current top_k candidates are retained; winner chunk
    texts are fetched afterwards by (pad_id, chunk_index), at most
    top_k rows. Same readable/workspace boundary as the pgvector
    path; O(library) CPU is the documented fallback price.
    """
    best: list = []
    batch: list = []

    async def flush(rows):
        if not rows:
            return
        scored = await run_in_threadpool(_rank_knn_batch, query_embedding, rows)
        best.extend(scored)
        best.sort(key=lambda item: -item[0])
        del best[top_k:]

    async for row in PadEmbedding.stream_for_owner(
        session, user_id, scope, batch_size=_KNN_FALLBACK_BATCH
    ):
        batch.append(row)
        if len(batch) >= _KNN_FALLBACK_BATCH:
            await flush(batch)
            batch = []
    await flush(batch)
    if not best:
        return []
    from sqlalchemy import and_, or_

    rows = (await session.execute(
        sa_select(PadEmbedding.pad_id, PadEmbedding.chunk_index,
                  PadEmbedding.chunk_text)
        .where(or_(*[
            and_(PadEmbedding.pad_id == pad_id,
                 PadEmbedding.chunk_index == chunk_index)
            for _score, pad_id, chunk_index, _name in best
        ]))
    )).all()
    texts = {(r.pad_id, r.chunk_index): r.chunk_text for r in rows}
    return [
        {"score": float(score), "pad_id": str(pad_id),
         "pad_name": name,
         "chunk_text": texts.get((pad_id, chunk_index), ""),
         "match": "semantic"}
        for score, pad_id, chunk_index, name in best
    ]


@router.post("/rag/knn")
async def knn(
    body: KnnRequest,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Return top-k owner-scoped chunks matching the caller's query embedding.

    When the raw question is supplied, exact-word matches (including fresh
    notes not embedded yet) are merged in: a pad covering every query term
    outranks a merely similar one, and no semantic hit below min_score is
    returned to fill the list.
    """
    if not all(math.isfinite(x) for x in body.query_embedding):
        raise HTTPException(422, "query_embedding must contain finite numbers")
    top_k = _clamp_knn_top_k(body.top_k)
    scope = await _workspace_scope(session, user.id, body.workspace_id)
    semantic: list[dict] = []
    try:
        rows = await PadEmbedding.knn(
            session, user.id, body.query_embedding,
            top_k * 4, workspace_id=scope,
        )
        semantic = [
            {"score": round(float(r.score), 4), "pad_id": str(r.pad_id),
             "pad_name": r.display_name, "chunk_text": r.chunk_text,
             "match": "semantic"}
            for r in rows if r.score > body.min_score
        ][:top_k]
    except Exception:
        # pgvector unavailable/broken at query time: same degradation
        # as /related-pads -- exact streamed ranking over the same
        # embedding_vec column instead of 500-ing the chat. Rollback
        # first: a failed statement poisons the transaction.
        log_best_effort_failure(logger, "rag_knn_pgvector")
        await session.rollback()
        semantic = [
            {**r, "score": round(r["score"], 4)}
            for r in await _knn_fallback_streamed(
                session, user.id, scope, body.query_embedding, top_k
            )
            if r["score"] > body.min_score
        ]
    if not body.query:
        return {"results": semantic}
    merged: dict = {}
    for r in semantic:  # best chunk per pad; semantic is score-sorted
        merged.setdefault(r["pad_id"], r)
    for hit in await _lexical_matches(session, user.id, scope, body.query):
        current = merged.get(hit["pad_id"])
        if current is None:
            merged[hit["pad_id"]] = hit
        elif hit["score"] > current["score"]:
            # Exact words beat similarity for the same pad; keep the
            # excerpt that actually contains them for citation.
            merged[hit["pad_id"]] = {**hit, "score": hit["score"]}
    results = sorted(merged.values(), key=lambda r: -r["score"])[:top_k]
    return {"results": results}


# ── Related pads (bounded pgvector KNN; streamed legacy fallback) ─────────
#
# "For this pad, which other pads are semantically closest?" — reuses stored
# chunk embeddings, no Ollama call. Max-pool over (target_chunk ×
# candidate_chunk) pairs so a candidate scores its best matching chunk,
# not its average.
#
# Incident 2026-12-19 12:15 Paris: this endpoint OOM-killed the prod
# container (cgroup 4 Gio, uvicorn anon-rss 4.12 Go, exit 137, 502s
# until restart). It loaded *every* readable chunk's embedding and
# chunk_text via the since-removed get_all_for_owner (real library:
# 33,969 chunks, 768 dims, ~26M floats, 82 Mo of text) and ranked in
# pure Python. The ranking semantics are preserved, the memory shape
# is not:
#
# * Primary path (target has embedding_vec rows): one
#   pgvector KNN per target chunk vector, each returning at most
#   _RELATED_CANDIDATES_PER_VECTOR small (pad_id, display_name, score)
#   rows — never chunk_text, never a candidate embedding. Best score
#   per pad is fused in Python over those bounded rows, which is the
#   same max-pool as before over the retrieved neighbourhood.
# * Target side is bounded too: at most _RELATED_MAX_TARGET_VECTORS
#   chunk vectors, evenly sampled by chunk_index in SQL when the pad
#   has more (a match that only exists in an unsampled chunk of a
#   >64-chunk pad can be missed — the documented price of the bound;
#   index-chunks caps a pad at 512 chunks, typical pads have <10).
# * Honest approximation limits of the primary path: HNSW is
#   approximate, and a candidate pad whose every chunk ranks below
#   the per-vector limit for every target vector is missed. The
#   limit (>=200, 50x top_k) makes that a pad crowded out by
#   hundreds of nearer chunks of other pads; candidate chunks with
#   embedding_vec NULL (wrong dimension at write time) are skipped,
#   exactly like the /rag/knn pgvector path.
# * Fallback (KNN error at query time): the exact ranking over the
#   same embedding_vec column, streamed in bounded batches
#   (PadEmbedding.stream_for_owner, no chunk_text) and ranked batch
#   by batch in the threadpool. Exact max-pool, O(library) CPU,
#   O(batch) memory — degraded latency, never an OOM.

_RELATED_MAX_TARGET_VECTORS = 64
_RELATED_MAX_TOP_K = 50
_RELATED_CANDIDATES_PER_VECTOR_CAP = 1000
_RELATED_FALLBACK_BATCH = 256


class RelatedPadsRequest(BaseModel):
    pad_id: str
    top_k: int = 5
    min_score: float = 0.35
    # #62 lot 2: candidates restricted to this workspace (member only);
    # the target pad itself only needs to be readable.
    workspace_id: Optional[UUID] = None


def _related_limits(top_k: int) -> tuple[int, int]:
    """(effective top_k, per-target-vector KNN limit), both bounded.

    top_k arrives unbounded from the client; clamping it (instead of
    422-ing) keeps old clients working while capping every downstream
    allocation. The per-vector limit is generous (50 candidate chunks
    per requested neighbour, at least 200) so best-per-pad fusion has
    room to survive one pad owning many near-duplicate chunks.
    """
    effective_top_k = min(max(top_k, 0), _RELATED_MAX_TOP_K)
    per_vector = min(
        max(effective_top_k * 50, 200),
        _RELATED_CANDIDATES_PER_VECTOR_CAP,
    )
    return effective_top_k, per_vector


def _merge_related_rows(
    best: dict[UUID, tuple[float, str]], rows, target_pad_id: UUID
) -> dict[UUID, tuple[float, str]]:
    """Fuse bounded KNN rows into best-score-per-pad (max-pool).

    Scores are floored at 0.0 to match _rank_related, whose
    best_local starts at 0.0 (an all-negative candidate scored 0.0,
    then fell under any positive min_score).
    """
    for row in rows:
        if row.pad_id == target_pad_id:
            continue
        score = max(float(row.score), 0.0)
        cur = best.get(row.pad_id)
        if cur is None or score > cur[0]:
            best[row.pad_id] = (score, row.display_name)
    return best


def _sorted_related(
    best: dict[UUID, tuple[float, str]]
) -> list[tuple[float, UUID, str]]:
    return sorted(
        [(sc, pid, name) for pid, (sc, name) in best.items()],
        key=lambda x: x[0],
        reverse=True,
    )


def _rank_related(
    target_vectors: list[list[float]],
    candidate_rows: list,
    target_pad_id: UUID,
) -> list[tuple[float, UUID, str]]:
    """Exact max-pool cosine over one bounded batch of candidate rows."""
    tnorms = [math.sqrt(sum(x * x for x in v)) for v in target_vectors]
    best: dict[UUID, tuple[float, str]] = {}
    for row in candidate_rows:
        if row.pad_id == target_pad_id:
            continue
        emb = row.embedding_vec
        if emb is None:
            continue
        rn = math.sqrt(sum(x * x for x in emb))
        if rn == 0:
            continue
        best_local = 0.0
        for v, tn in zip(target_vectors, tnorms):
            if tn == 0:
                continue
            score = sum(x * y for x, y in zip(v, emb)) / (tn * rn)
            if score > best_local:
                best_local = score
        cur = best.get(row.pad_id)
        if cur is None or best_local > cur[0]:
            best[row.pad_id] = (best_local, row.display_name)
    return _sorted_related(best)


async def _related_fallback_streamed(
    session, user_id, scope, target_vectors, target_pad_id
) -> list[tuple[float, UUID, str]]:
    """Exact legacy ranking over streamed batches (bounded memory)."""
    best: dict[UUID, tuple[float, str]] = {}
    batch: list = []

    async def flush(rows):
        if not rows:
            return
        for score, pid, name in await run_in_threadpool(
            _rank_related, target_vectors, rows, target_pad_id
        ):
            cur = best.get(pid)
            if cur is None or score > cur[0]:
                best[pid] = (score, name)

    async for row in PadEmbedding.stream_for_owner(
        session, user_id, scope, batch_size=_RELATED_FALLBACK_BATCH
    ):
        batch.append(row)
        if len(batch) >= _RELATED_FALLBACK_BATCH:
            await flush(batch)
            batch = []
    await flush(batch)
    return _sorted_related(best)


@router.post("/related-pads")
async def related_pads(
    body: RelatedPadsRequest,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Find pads semantically closest to the given one."""
    try:
        pad_uuid = UUID(body.pad_id)
    except Exception:
        raise HTTPException(400, "invalid pad_id")
    # Scope gate first: a non-member workspace is a 404 whatever the
    # target pad's indexing state is.
    scope = await _workspace_scope(session, user.id, body.workspace_id)
    top_k, per_vector_limit = _related_limits(body.top_k)

    target_vectors = await PadEmbedding.target_vectors(
        session, pad_uuid, user.id, limit=_RELATED_MAX_TARGET_VECTORS,
    )
    if not target_vectors:
        return {"related": [], "reason": "not-indexed"}
    # A zero vector has no cosine direction (pgvector would return
    # NaN distances); _rank_related already skipped such targets.
    target_vectors = [
        v for v in target_vectors if any(x != 0 for x in v)
    ]
    if not target_vectors or top_k == 0:
        return {"related": [], "min_score": body.min_score}

    scored: Optional[list[tuple[float, UUID, str]]] = None
    try:
        best: dict[UUID, tuple[float, str]] = {}
        for vector in target_vectors:
            rows = await PadEmbedding.related_knn(
                session, user.id, vector, per_vector_limit,
                exclude_pad_id=pad_uuid, workspace_id=scope,
            )
            _merge_related_rows(best, rows, pad_uuid)
        scored = _sorted_related(best)
    except Exception:
        # pgvector unavailable/broken at query time: degrade to
        # the exact streamed ranking instead of 500-ing the
        # panel. Rollback first — a failed statement poisons
        # the transaction for the fallback queries.
        log_best_effort_failure(
            logger, "related_pads_pgvector", pad_id=pad_uuid
        )
        await session.rollback()
        scored = None
    if scored is None:
        scored = await _related_fallback_streamed(
            session, user.id, scope, target_vectors, pad_uuid
        )
    top = [(s, pid, name) for s, pid, name in scored[:top_k] if s >= body.min_score]
    # Provenance for the linked-context panel: where each neighbour came
    # from (youtube/audio/pdf/…) and who authored it, when known. Same
    # readable scope as the ranking itself — no new visibility.
    provenance = {}
    if top:
        rows = (await session.execute(
            sa_select(PadStore.id, PadStore.source_type, PadStore.source_author)
            .where(PadStore.id.in_([pid for _, pid, _ in top]),
                   PadQueryService.readable_filter(user.id, scope))
        )).all()
        provenance = {r[0]: (r[1], r[2]) for r in rows}
    return {
        "related": [
            {
                "pad_id": str(pid), "pad_name": name, "score": round(s, 3),
                "source_type": provenance.get(pid, (None, None))[0],
                "source_author": provenance.get(pid, (None, None))[1],
            }
            for s, pid, name in top
        ],
        "min_score": body.min_score,
    }
