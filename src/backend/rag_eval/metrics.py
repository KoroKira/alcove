"""Ranking metrics for the RAG eval harness. Pure functions, no I/O."""
from __future__ import annotations

from collections.abc import Iterable, Sequence


def recall_at_k(ranked: Sequence[object], relevant: Iterable[object], k: int) -> float:
    """Share of relevant pads present in the first k ranked results."""
    rel = set(relevant)
    if not rel:
        raise ValueError("relevant must not be empty")
    if k <= 0:
        raise ValueError("k must be positive")
    return len(rel.intersection(ranked[:k])) / len(rel)


def reciprocal_rank(ranked: Sequence[object], relevant: Iterable[object]) -> float:
    """1 / rank of the first relevant pad, 0 when none is ranked."""
    rel = set(relevant)
    if not rel:
        raise ValueError("relevant must not be empty")
    for i, pad_id in enumerate(ranked, start=1):
        if pad_id in rel:
            return 1.0 / i
    return 0.0


def mean(values: Iterable[float]) -> float:
    vals = list(values)
    return sum(vals) / len(vals) if vals else 0.0
