"""Rank the fixture corpus with the production ranking code and score it.

Modes:
  * ``lexical``  — score_lexical only (exact words in title/tags/content)
  * ``semantic`` — score_semantic only (best-chunk cosine)
  * ``hybrid``   — the production path: both scores fused by
    services.hybrid_search.fuse, exactly as MCP search_pads does.

The lexical/semantic ablations rank purely by their own score (no
production floor/filter) so the numbers isolate each signal; the hybrid
mode keeps every production behaviour, including the semantic floor.
Fusion weights and the floor can be overridden for sweeps by patching the
module globals fuse() reads — production code itself is untouched.
"""
from __future__ import annotations

import contextlib
from collections.abc import Iterator, Sequence
from typing import Protocol

from services import hybrid_search
from services.hybrid_search import PadCandidate, fuse, query_terms, score_lexical, score_semantic

from .fixture import Fixture, FixtureQuery
from .metrics import mean, recall_at_k, reciprocal_rank

MODES = ("lexical", "semantic", "hybrid")


class Embedder(Protocol):
    name: str

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


@contextlib.contextmanager
def _fusion_params(lexical_weight: float | None,
                   semantic_floor: float | None) -> Iterator[None]:
    saved = (hybrid_search.LEXICAL_WEIGHT, hybrid_search.SEMANTIC_WEIGHT,
             hybrid_search.SEMANTIC_FLOOR)
    try:
        if lexical_weight is not None:
            if not 0.0 <= lexical_weight <= 1.0:
                raise ValueError("lexical_weight must be in [0, 1]")
            hybrid_search.LEXICAL_WEIGHT = lexical_weight
            hybrid_search.SEMANTIC_WEIGHT = 1.0 - lexical_weight
        if semantic_floor is not None:
            hybrid_search.SEMANTIC_FLOOR = semantic_floor
        yield
    finally:
        (hybrid_search.LEXICAL_WEIGHT, hybrid_search.SEMANTIC_WEIGHT,
         hybrid_search.SEMANTIC_FLOOR) = saved


class _Corpus:
    """Fixture pads with precomputed chunk embeddings; fresh candidates
    per query because the scorers mutate PadCandidate in place."""

    def __init__(self, fixture: Fixture, embedder: Embedder) -> None:
        self.fixture = fixture
        texts = [chunk for pad in fixture.pads for chunk in pad.chunks]
        vectors = embedder.embed(texts) if texts else []
        self._chunks: dict[str, list[tuple[str, list[float]]]] = {}
        i = 0
        for pad in fixture.pads:
            self._chunks[pad.id] = [(c, vectors[i + j]) for j, c in enumerate(pad.chunks)]
            i += len(pad.chunks)
        self.embedder = embedder

    def candidates(self) -> list[PadCandidate]:
        return [
            PadCandidate(pad_id=pad.id, title=pad.title, folder=pad.folder,
                         tags=list(pad.tags), chunks=list(self._chunks[pad.id]))
            for pad in self.fixture.pads
        ]

    def rank(self, query: FixtureQuery, mode: str, top_k: int,
             lexical_weight: float | None = None,
             semantic_floor: float | None = None) -> list[str]:
        cands = self.candidates()
        if mode == "lexical":
            score_lexical(query_terms(query.query), cands)
            ranked = sorted((c for c in cands if c.lexical > 0),
                            key=lambda c: (-c.lexical, str(c.pad_id)))
            return [str(c.pad_id) for c in ranked[:top_k]]
        q_vec = self.embedder.embed([query.query])[0]
        score_semantic(q_vec, cands)
        if mode == "semantic":
            ranked = sorted(cands, key=lambda c: (-c.semantic, str(c.pad_id)))
            return [str(c.pad_id) for c in ranked[:top_k]]
        if mode == "hybrid":
            score_lexical(query_terms(query.query), cands)
            with _fusion_params(lexical_weight, semantic_floor):
                return [str(c.pad_id) for c in fuse(cands, top_k)]
        raise ValueError(f"unknown mode {mode!r}, expected one of {MODES}")


def evaluate(fixture: Fixture, embedder: Embedder, modes: Sequence[str] = MODES,
             top_k: int = 5, lexical_weight: float | None = None,
             semantic_floor: float | None = None) -> dict:
    """Run every query in every mode; return metrics + per-query detail."""
    corpus = _Corpus(fixture, embedder)
    result: dict = {
        "fixture_version": fixture.version,
        "pads": len(fixture.pads),
        "queries": len(fixture.queries),
        "embedder": embedder.name,
        # Which real model produced the numbers (None for the hashing
        # proxy): a real-model summary must be self-describing.
        "embedder_model": getattr(embedder, "model", None),
        "top_k": top_k,
        "modes": {},
    }
    for mode in modes:
        per_query = []
        for query in fixture.queries:
            ranked = corpus.rank(query, mode, top_k, lexical_weight, semantic_floor)
            per_query.append({
                "id": query.id,
                "category": query.category,
                "ranked": ranked,
                "recall": recall_at_k(ranked, query.expected, top_k),
                "rr": reciprocal_rank(ranked, query.expected),
            })
        by_category: dict[str, dict] = {}
        for category in sorted({q["category"] for q in per_query}):
            rows = [q for q in per_query if q["category"] == category]
            by_category[category] = {
                "queries": len(rows),
                f"recall@{top_k}": mean(r["recall"] for r in rows),
                "mrr": mean(r["rr"] for r in rows),
            }
        result["modes"][mode] = {
            f"recall@{top_k}": mean(q["recall"] for q in per_query),
            "mrr": mean(q["rr"] for q in per_query),
            "by_category": by_category,
            "per_query": per_query,
        }
    return result


def sweep_lexical_weight(fixture: Fixture, embedder: Embedder,
                         weights: Sequence[float] = (0.0, 0.2, 0.4, 0.5, 0.6, 0.7, 0.8, 1.0),
                         top_k: int = 5,
                         semantic_floor: float | None = None) -> list[dict]:
    """Hybrid metrics across fusion weights, to justify the chosen weight."""
    rows = []
    for weight in weights:
        res = evaluate(fixture, embedder, modes=("hybrid",), top_k=top_k,
                       lexical_weight=weight, semantic_floor=semantic_floor)
        hybrid = res["modes"]["hybrid"]
        rows.append({
            "lexical_weight": weight,
            "semantic_weight": round(1.0 - weight, 10),
            f"recall@{top_k}": hybrid[f"recall@{top_k}"],
            "mrr": hybrid["mrr"],
        })
    return rows
