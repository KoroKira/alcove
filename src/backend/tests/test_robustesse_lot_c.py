"""Lot C robustesse (2026-12-19): bounded embeddings everywhere.

Four unbounded paths remained after the /related-pads OOM fix:

1. MCP similar_pads loaded every chunk embedding (JSONB) of every
   owner pad and averaged centroids in Python.
2. Duplicates / cluster suggestions / ingest suggestions loaded up
   to 2,000 full PadStore rows (``data`` included) plus all their
   chunk embeddings, then ran a pure-Python N x N cosine loop.
3. The knowledge graph built a full N x N similarity matrix (no
   cap) and its anomaly fallback materialised every JSONB embedding.
4. MCP search_pads' fallback materialised every chunk text (and
   JSONB embedding) via load_all_chunks.

These tests pin equivalence with the legacy computations (reference
implementations below) and the new bounds (SQL statements, blocked
pairwise, streamed aggregates, semaphore, cache).
"""

import asyncio
import math
import random
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest


def _random_centroids(n, dim=16, seed=7):
    from services.similarity import centroid

    rng = random.Random(seed)
    pads, centroids = [], {}
    from services.similarity import PadInfo

    for i in range(n):
        # Clustered directions so thresholds actually bite.
        base = [0.0] * dim
        base[i % 5] = 1.0
        vec = [b + rng.uniform(-0.25, 0.25) for b in base]
        pad = PadInfo(str(i), f"Pad {i}", folder=None,
                      tags=[f"t{i % 5}"] if i % 3 else [])
        pads.append(pad)
        centroids[pad.id] = centroid([vec])
    return pads, centroids


# --- 1. similarity core: accumulator, blocked pairwise, cache --------

def test_centroid_accumulator_matches_legacy_centroid():
    from services.similarity import CentroidAccumulator, centroid

    cases = [
        [],
        [[0.0, 0.0]],
        [[1.0, 0.0], [], [0.0, 1.0], [1.0, 1.0, 1.0]],  # wrong dim skipped
        [[0.3, -0.4], [0.3, -0.4], [-0.6, 0.8]],
        [[1.0, 0.0], [-1.0, 0.0]],  # zero mean
    ]
    for vectors in cases:
        acc = CentroidAccumulator()
        for vec in vectors:
            acc.add(vec)
        expected = centroid(vectors)
        got = acc.centroid()
        if expected is None:
            assert got is None
        else:
            assert got == pytest.approx(expected, abs=1e-12)


def test_pairwise_above_matches_legacy_double_loop():
    from services.similarity import cosine, pairwise_above

    _pads, centroids = _random_centroids(120)
    ids = list(centroids)
    for threshold in (0.72, 0.92):
        kept, pairs = pairwise_above(ids, centroids, threshold,
                                     block_rows=7)  # force many blocks
        legacy = [
            (i, j, cosine(centroids[ids[i]], centroids[ids[j]]))
            for i in range(len(ids)) for j in range(i + 1, len(ids))
            if cosine(centroids[ids[i]], centroids[ids[j]]) >= threshold
        ]
        assert kept == ids
        assert [(i, j) for i, j, _s in pairs] == [(i, j) for i, j, _s in legacy]
        for (_i, _j, score), (_li, _lj, legacy_score) in zip(pairs, legacy):
            assert score == pytest.approx(legacy_score, abs=1e-12)


def test_find_duplicates_and_clusters_match_legacy(monkeypatch):
    import services.similarity as similarity
    from services.similarity import (
        cosine, find_duplicates, suggest_clusters,
    )

    pads, centroids = _random_centroids(90)
    # Legacy reference: pure-Python double loops over the same inputs.
    legacy_pairs = set()
    indexed = [p for p in pads if p.id in centroids]
    for i, a in enumerate(indexed):
        for b in indexed[i + 1:]:
            if cosine(centroids[a.id], centroids[b.id]) >= 0.92:
                legacy_pairs.add(tuple(sorted((a.id, b.id))))
    dups = find_duplicates(pads, centroids, limit=10_000)
    got_pairs = {
        tuple(sorted((d["a"]["pad_id"], d["b"]["pad_id"])))
        for d in dups if d["reason"] == "near_duplicate"
    }
    assert got_pairs == legacy_pairs

    # Tiny blocks must not change clusters either.
    monkeypatch.setattr(similarity, "PAIRWISE_BLOCK_ROWS", 3)
    small_blocks = suggest_clusters(pads, centroids, limit=100)
    monkeypatch.setattr(similarity, "PAIRWISE_BLOCK_ROWS", 256)
    big_blocks = suggest_clusters(pads, centroids, limit=100)
    assert small_blocks == big_blocks
    assert big_blocks  # the fixture really clusters


def test_semantic_neighbours_blocked_matches_legacy():
    from services.ingest_suggestions import semantic_neighbours
    from services.similarity import centroid, cosine

    pads, centroids = _random_centroids(80)
    query = centroid([[1.0] + [0.0] * 15])
    got = semantic_neighbours(pads, centroids, query)
    legacy = sorted(
        (
            {"pad": pad, "score": round(cosine(query, centroids[pad.id]), 3),
             "basis": "semantic"}
            for pad in pads
            if cosine(query, centroids[pad.id]) >= 0.72
        ),
        key=lambda n: -n["score"],
    )[:5]
    assert [(n["pad"].id, n["score"]) for n in got] == [
        (n["pad"].id, n["score"]) for n in legacy
    ]


def test_suggestion_cache_ttl_and_bound():
    from services.similarity import (
        suggestion_cache_clear, suggestion_cache_get, suggestion_cache_put,
    )

    suggestion_cache_clear()
    suggestion_cache_put(("k",), {"v": 1}, ttl=60)
    assert suggestion_cache_get(("k",)) == {"v": 1}
    suggestion_cache_put(("expired",), 1, ttl=-1)
    assert suggestion_cache_get(("expired",)) is None
    for i in range(200):
        suggestion_cache_put((i,), i, ttl=60)
    # Bounded: oldest entries were evicted, newest survive.
    assert suggestion_cache_get((199,)) == 199
    assert suggestion_cache_get((0,)) is None
    suggestion_cache_clear()


async def test_heavy_similarity_slot_bounds_concurrency():
    from services.similarity import (
        HEAVY_SIMILARITY_CONCURRENCY, heavy_similarity_slot,
    )

    running = peak = 0

    async def worker():
        nonlocal running, peak
        async with heavy_similarity_slot():
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.01)
            running -= 1

    await asyncio.gather(*(worker() for _ in range(10)))
    assert peak <= HEAVY_SIMILARITY_CONCURRENCY


# --- 2. SQL bounds: centroids, KNN, projection, streams --------------

def test_centroid_sql_is_bounded_and_never_selects_text_or_data():
    from database.models.embedding_model import PadEmbedding

    stmt = PadEmbedding._centroids_stmt([uuid4(), uuid4()], max_chunks=6)
    sql = str(stmt.compile(compile_kwargs={"literal_binds": False}))
    assert "avg" in sql and "embedding_vec" in sql
    assert "GROUP BY" in sql
    assert "chunk_text" not in sql
    assert "embedding," not in sql.replace("embedding_vec", "")


def test_centroid_knn_sql_is_limited_and_scoped():
    from database.models.embedding_model import PadEmbedding

    stmt = PadEmbedding._centroid_knn_stmt(uuid4(), uuid4(), 5)
    sql = str(stmt.compile(compile_kwargs={"literal_binds": False}))
    assert "<=>" in sql
    assert "LIMIT" in sql
    assert "chunk_text" not in sql
    assert "owner_id" in sql
    assert "deleted_at IS NULL" in sql


def test_stream_statements_never_select_chunk_text():
    from database.models.embedding_model import PadEmbedding

    for stmt in (
        PadEmbedding._stream_pad_embeddings_stmt([uuid4()], max_chunks=6),
        # stream_owner_embeddings builds its stmt inline; the pad one
        # shares the shape asserted here.
    ):
        sql = str(stmt.compile(compile_kwargs={"literal_binds": False}))
        assert "chunk_text" not in sql
        assert "ORDER BY" in sql


def test_owner_pads_projection_never_selects_data():
    from services.pad_centroids import owner_pads_projection_stmt

    sql = str(owner_pads_projection_stmt(uuid4()).compile(
        compile_kwargs={"literal_binds": False}))
    assert "pads.data" not in sql
    assert "LIMIT" in sql
    assert "deleted_at IS NULL" in sql


# --- 3. similar_pads fallback ranking equivalence ---------------------

def test_rank_similar_centroids_matches_legacy():
    from routers.mcp_router import _rank_similar_centroids
    from services.similarity import centroid, cosine

    rng = random.Random(3)
    target_id = uuid4()
    vectors = {target_id: [[1.0, 0.0, 0.0]]}
    titles = {target_id: "target"}
    for i in range(60):
        pid = uuid4()
        base = [1.0, 0.0, 0.0] if i % 2 else [0.0, 1.0, 0.0]
        vectors[pid] = [[b + rng.uniform(-0.3, 0.3) for b in base]]
        titles[pid] = f"pad {i}"
    centroids = {pid: centroid(v) for pid, v in vectors.items()}

    # Legacy loop, verbatim semantics.
    target = centroids[target_id]
    scored = []
    for pid, centre in centroids.items():
        if pid == target_id:
            continue
        if centre is not None:
            scored.append((cosine(target, centre), pid))
    scored.sort(reverse=True)
    legacy = [
        {"pad_id": str(pid), "title": titles[pid], "score": round(s, 3)}
        for s, pid in scored[:5] if s >= 0.35
    ]
    got = _rank_similar_centroids(target, centroids, titles, target_id, 5)
    assert got == legacy
    assert _rank_similar_centroids(None, centroids, titles, target_id, 5) == []


# --- 4. graph blocked edges equivalence --------------------------------

def test_graph_blocked_edges_match_full_matrix(monkeypatch):
    import numpy as np

    import routers.pad_router as pad_router
    import services.similarity as similarity

    rng = random.Random(11)
    ids = [uuid4() for _ in range(150)]
    reps = {}
    for i, pid in enumerate(ids):
        base = [0.0] * 8
        base[i % 4] = 1.0
        reps[pid] = [b + rng.uniform(-0.2, 0.2) for b in base]
    seen = {(str(ids[0]), str(ids[4]))}

    # Legacy N x N reference.
    matrix = np.asarray([reps[pid] for pid in ids], dtype=np.float32)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1
    sims = (matrix / norms) @ (matrix / norms).T
    left_idx, right_idx = np.where(np.triu(sims, k=1) >= .68)
    exact = [
        (float(sims[l, r]), ids[l], ids[r])
        for l, r in zip(left_idx.tolist(), right_idx.tolist())
    ]
    legacy_edges, degree = [], {}
    for score, left, right in sorted(exact, reverse=True):
        src, tgt = str(left), str(right)
        if degree.get(src, 0) >= 3 or degree.get(tgt, 0) >= 3:
            continue
        if (src, tgt) in seen or (tgt, src) in seen:
            continue
        legacy_edges.append(
            {"from": src, "to": tgt, "kind": "semantic",
             "score": round(score, 3)})
        degree[src] = degree.get(src, 0) + 1
        degree[tgt] = degree.get(tgt, 0) + 1

    monkeypatch.setattr(similarity, "PAIRWISE_BLOCK_ROWS", 7)
    got = pad_router._semantic_edges_from_reps(dict(reps), set(seen))
    assert got == legacy_edges
    assert got  # fixture really produces edges


# --- 5. search streamed aggregates equivalence -------------------------

def _search_fixture():
    from services.hybrid_search import PadCandidate

    rng = random.Random(5)
    words = ["waam", "ded", "thermo", "recette", "kanban"]
    candidates, rows = [], []
    for i in range(40):
        cand = PadCandidate(pad_id=UUID(int=i + 1), title=f"Pad {words[i % 5]} {i}",
                            folder=None, tags=())
        candidates.append(cand)
        for j in range(rng.randint(0, 6)):
            text = " ".join(rng.choice(words) for _ in range(12))
            emb = [rng.uniform(-1, 1) for _ in range(8)]
            rows.append((cand.pad_id, text, emb))
    return candidates, rows


def test_streamed_search_aggregates_match_legacy_scoring():
    from services.hybrid_search import (
        aggregate_chunk_batch, fuse, query_terms, score_lexical,
        score_semantic,
    )

    query_vec = [0.5, -0.2, 0.1, 0.9, 0.0, 0.3, -0.4, 0.2]
    terms = query_terms("waam thermo")

    legacy_cands, rows = _search_fixture()
    by_id = {c.pad_id: c for c in legacy_cands}
    for pad_id, text, emb in rows:
        by_id[pad_id].chunks.append((text, emb))
    score_semantic(query_vec, legacy_cands)
    score_lexical(terms, legacy_cands)
    legacy_top = fuse(legacy_cands, 10)

    streamed_cands, rows2 = _search_fixture()
    assert rows == rows2
    by_id2 = {c.pad_id: c for c in streamed_cands}
    for start in range(0, len(rows2), 13):  # batches cross pad borders
        aggregate_chunk_batch(by_id2, rows2[start:start + 13], terms,
                              query_vec)
    assert all(not c.chunks for c in streamed_cands)
    score_lexical(terms, streamed_cands)
    streamed_top = fuse(streamed_cands, 10)

    assert [c.pad_id for c in streamed_top] == [c.pad_id for c in legacy_top]
    for got, expected in zip(streamed_top, legacy_top):
        assert got.semantic == pytest.approx(expected.semantic, abs=1e-9)
        assert got.lexical == pytest.approx(expected.lexical, abs=1e-12)
        assert got.best_chunk == expected.best_chunk
        assert got.matched_terms == expected.matched_terms


def test_streamed_search_lexical_only_matches_legacy():
    from services.hybrid_search import (
        aggregate_chunk_batch, query_terms, score_lexical,
    )

    terms = query_terms("ded recette")
    legacy_cands, rows = _search_fixture()
    by_id = {c.pad_id: c for c in legacy_cands}
    for pad_id, text, emb in rows:
        by_id[pad_id].chunks.append((text, None))
    score_lexical(terms, legacy_cands)

    streamed_cands, _rows = _search_fixture()
    by_id2 = {c.pad_id: c for c in streamed_cands}
    aggregate_chunk_batch(
        by_id2, [(pid, text, None) for pid, text, _e in rows], terms, None
    )
    score_lexical(terms, streamed_cands)
    for got, expected in zip(streamed_cands, legacy_cands):
        assert got.lexical == pytest.approx(expected.lexical, abs=1e-12)
        assert got.matched_terms == expected.matched_terms


def test_no_unbounded_loaders_left_in_lot_c_paths():
    """Guard: the four lot C paths must not regress to full loads."""
    import inspect

    import routers.ingest_router as ingest_router
    import routers.mcp_router as mcp_router
    import routers.pad_router as pad_router

    assert "load_all_chunks" not in inspect.getsource(mcp_router)
    similar_src = inspect.getsource(mcp_router._tool_similar_pads)
    assert "centroid_knn" in similar_src
    assert "stream_owner_embeddings" in similar_src
    assert ".all()" not in similar_src
    ingest_src = inspect.getsource(ingest_router.ingest_suggestions)
    assert "load_owner_pads" in ingest_src
    assert "select(PadStore)" not in ingest_src
    graph_src = inspect.getsource(pad_router._graph_semantic_edges)
    assert "stream_pad_embeddings" in graph_src
    assert ".all()" not in graph_src


# --- 6. real PostgreSQL: SQL centroids / KNN / streamed fallback ------

def _vec768(*coords):
    vec = [0.0] * 768
    for index, value in coords:
        vec[index] = value
    return vec


@pytest.mark.integration
async def test_similar_pads_sql_centroids_and_streamed_fallback(
    integration_session,
):
    from database.models import PadStore, UserStore
    from database.models.embedding_model import PadEmbedding
    from routers.mcp_router import _tool_similar_pads
    from services.pad_centroids import centroids_for_pads, load_owner_pads
    from services.similarity import centroid

    session = integration_session
    owner, stranger = uuid4(), uuid4()
    for uid in (owner, stranger):
        session.add(UserStore(id=uid, username=f"lotc-{uid}",
                              email=f"{uid}@example.test"))
    await session.flush()

    async def make_pad(user, name, vectors):
        pad = PadStore(id=uuid4(), owner_id=user, display_name=name,
                       data={"content": "x" * 5000}, pad_type="document",
                       sharing_policy="private", whitelist=[])
        session.add(pad)
        await session.flush()
        await PadEmbedding.upsert_chunks(
            session, pad.id,
            [(i, f"chunk {i}", vec) for i, vec in enumerate(vectors)],
        )
        await session.commit()
        return pad

    target = await make_pad(owner, "Cible", [_vec768((0, 1.0)),
                                             _vec768((0, 1.0), (1, 0.2))])
    near = await make_pad(owner, "Proche", [_vec768((0, 1.0), (1, 0.1))])
    far = await make_pad(owner, "Loin", [_vec768((2, 1.0))])
    await make_pad(stranger, "Secret", [_vec768((0, 1.0))])

    # SQL centroid path: near wins, far under the floor, stranger out.
    result = await _tool_similar_pads(
        {"pad_id": str(target.id), "limit": 5}, owner, session
    )
    assert [r["pad_id"] for r in result["similar"]] == [str(near.id)]
    assert result["similar"][0]["score"] > 0.9

    # SQL centroids equal the legacy Python centroid (float32 copies).
    centroids = await centroids_for_pads(session, [target.id, near.id])
    expected = centroid([_vec768((0, 1.0)), _vec768((0, 1.0), (1, 0.2))])
    assert centroids[str(target.id)] == pytest.approx(expected, abs=1e-6)

    # Projection loads metadata only, owner-scoped.
    pads, fingerprint = await load_owner_pads(session, owner)
    assert {p.title for p in pads} == {"Cible", "Proche", "Loin"}
    assert fingerprint[0] == 3

    # A chunk with no vector (wrong dimension at write time) forces
    # the streamed path over embedding_vec, with the same winner.
    session.add(PadEmbedding(
        pad_id=far.id, chunk_index=1, chunk_text="anomalie",
        embedding_vec=None,
    ))
    await session.commit()
    result = await _tool_similar_pads(
        {"pad_id": str(target.id), "limit": 5}, owner, session
    )
    assert [r["pad_id"] for r in result["similar"]] == [str(near.id)]
