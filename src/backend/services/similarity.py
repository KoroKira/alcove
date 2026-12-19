"""Pad-to-pad similarity: duplicates + cluster suggestions (#122).

Centroid cosine over stored chunk embeddings (pure Python, no Ollama
call). Suggestions only — nothing here moves, merges or deletes a pad;
the user confirms every action in the UI.

Thresholds are deliberately conservative: a false "duplicate" is
worse than a missed one. Exact source_url / normalized-title matches
are reported separately from semantic near-duplicates.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
import unicodedata
from collections import Counter, defaultdict
from contextlib import asynccontextmanager
from typing import Iterable, Optional

from services.provenance import canonical_url

DUPLICATE_THRESHOLD = 0.92   # centroid cosine: near-copy territory
CLUSTER_THRESHOLD = 0.72     # mutually similar enough to suggest a folder
MAX_PADS_SCANNED = 2000
# Lot C (robustesse 2026-12-19): pairwise cosine runs in row blocks so
# the similarity matrix is never N x N in RAM (2,000 scanned pads was a
# 4M-float matrix plus a pure-Python double loop; the graph path had no
# cap at all). 256 rows x N float32 stays a few MiB at any library size.
PAIRWISE_BLOCK_ROWS = 256
# Heavy similarity work (duplicates / clusters / graph / similar_pads /
# ingest suggestions) is capped process-wide: a handful of concurrent
# scans is fine, a burst must queue instead of multiplying matrices.
HEAVY_SIMILARITY_CONCURRENCY = 2
# Suggestion results are cached briefly, keyed by a fingerprint of the
# scanned pads + embeddings (see routers), so repeat opens of the
# duplicates/clusters/graph panels do not rescan. Suggestions only --
# a few seconds of staleness can never move or delete anything.
SUGGESTION_CACHE_TTL_SECONDS = 30.0
_SUGGESTION_CACHE_MAX_ENTRIES = 32


def centroid(vectors: Iterable[list[float]]) -> Optional[list[float]]:
    rows = [v for v in vectors if v]
    if not rows:
        return None
    dim = len(rows[0])
    rows = [v for v in rows if len(v) == dim]
    if not rows:
        return None
    mean = [sum(v[i] for v in rows) / len(rows) for i in range(dim)]
    norm = math.sqrt(sum(x * x for x in mean))
    if norm == 0:
        return None
    return [x / norm for x in mean]


def cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))  # centroids are unit-norm


class CentroidAccumulator:
    """Streaming equivalent of ``centroid(vectors)`` for one pad.

    The legacy loaders materialised every chunk vector of every pad
    (JSONB, ~26M floats on the real library) before averaging. This
    keeps only the running sum: feed vectors batch by batch from a
    server-side cursor, discard each batch. Semantics match
    ``centroid`` exactly: empty vectors are skipped, the first
    non-empty vector fixes the dimension, vectors of another
    dimension are skipped, the mean is unit-normalised, a zero mean
    yields None.
    """

    __slots__ = ("_sum", "_count", "_dim")

    def __init__(self) -> None:
        self._sum: Optional[list[float]] = None
        self._count = 0
        self._dim: Optional[int] = None

    def add(self, vector) -> None:
        if not vector:
            return
        if self._dim is None:
            self._dim = len(vector)
            self._sum = [0.0] * self._dim
        if len(vector) != self._dim:
            return
        total = self._sum
        for i, value in enumerate(vector):
            total[i] += value
        self._count += 1

    @property
    def count(self) -> int:
        return self._count

    def centroid(self) -> Optional[list[float]]:
        if not self._count or self._sum is None:
            return None
        mean = [x / self._count for x in self._sum]
        norm = math.sqrt(sum(x * x for x in mean))
        if norm == 0:
            return None
        return [x / norm for x in mean]


def normalize_centroid(vector) -> Optional[list[float]]:
    """Unit-normalise a SQL ``avg(embedding_vec)`` centroid.

    ``centroid()`` returns unit-norm vectors and ``cosine()`` relies
    on it; a raw SQL average is not unit-norm. Zero/empty -> None,
    same as ``centroid``.
    """
    if not vector:
        return None
    norm = math.sqrt(sum(float(x) * float(x) for x in vector))
    if norm == 0:
        return None
    return [float(x) / norm for x in vector]


def _centroid_matrix(ids, centroids):
    """(ids, unit-norm float64 matrix) for ids present in centroids.

    Centroids of a different dimension than the first one are dropped
    (legacy ``cosine`` scored them 0.0, i.e. below every threshold
    used here, so dropping is equivalent for thresholded pairs).
    float64 keeps scores bit-close to the pure-Python dot product.
    """
    import numpy as np

    kept, rows = [], []
    dim = None
    for pid in ids:
        vec = centroids.get(pid)
        if not vec:
            continue
        if dim is None:
            dim = len(vec)
        if len(vec) != dim:
            continue
        kept.append(pid)
        rows.append(vec)
    if not rows:
        return [], None
    return kept, np.asarray(rows, dtype=np.float64)


def pairwise_above(ids, centroids, threshold: float,
                   block_rows: int = PAIRWISE_BLOCK_ROWS):
    """Yield (i, j, score) with i < j and cosine >= threshold, blocked.

    ``ids``/``centroids`` are as in ``find_duplicates``; indices refer
    to the filtered id list returned alongside. Only one
    ``block_rows x N`` similarity block exists at a time. Scores are
    the same dot products the legacy double loop computed (centroids
    are unit-norm); block boundaries do not change results.
    """
    kept, matrix = _centroid_matrix(ids, centroids)
    if matrix is None or len(kept) < 2:
        return kept, []
    pairs = []
    n = len(kept)
    for start in range(0, n, block_rows):
        stop = min(start + block_rows, n)
        block = matrix[start:stop] @ matrix.T
        for offset in range(stop - start):
            i = start + offset
            row = block[offset, i + 1:]
            for j_offset in _above_indices(row, threshold):
                pairs.append((i, i + 1 + j_offset, float(row[j_offset])))
    return kept, pairs


def _above_indices(row, threshold: float):
    import numpy as np

    return np.nonzero(row >= threshold)[0].tolist()


# --- process-wide heavy-work semaphore + suggestion cache -------------

_heavy_semaphores: dict[int, asyncio.Semaphore] = {}


def _heavy_semaphore() -> asyncio.Semaphore:
    # One semaphore per event loop (tests run several loops in one
    # process; a semaphore bound to a dead loop would wedge).
    loop = asyncio.get_running_loop()
    semaphore = _heavy_semaphores.get(id(loop))
    if semaphore is None:
        semaphore = asyncio.Semaphore(HEAVY_SIMILARITY_CONCURRENCY)
        _heavy_semaphores[id(loop)] = semaphore
    return semaphore


@asynccontextmanager
async def heavy_similarity_slot():
    """Bound concurrent heavy similarity scans process-wide."""
    async with _heavy_semaphore():
        yield


_suggestion_cache: dict[tuple, tuple[float, object]] = {}


def suggestion_cache_get(key: tuple):
    entry = _suggestion_cache.get(key)
    if entry is None:
        return None
    expires_at, value = entry
    if time.monotonic() >= expires_at:
        _suggestion_cache.pop(key, None)
        return None
    return value


def suggestion_cache_put(key: tuple, value,
                         ttl: float = SUGGESTION_CACHE_TTL_SECONDS) -> None:
    if len(_suggestion_cache) >= _SUGGESTION_CACHE_MAX_ENTRIES:
        # Drop expired first, then oldest: the cache is a courtesy,
        # never a reason to grow without bound.
        now = time.monotonic()
        for stale in [k for k, (exp, _v) in _suggestion_cache.items()
                      if exp <= now]:
            _suggestion_cache.pop(stale, None)
        while len(_suggestion_cache) >= _SUGGESTION_CACHE_MAX_ENTRIES:
            _suggestion_cache.pop(next(iter(_suggestion_cache)), None)
    _suggestion_cache[key] = (time.monotonic() + ttl, value)


def suggestion_cache_clear() -> None:
    _suggestion_cache.clear()


def normalize_title(title: str) -> str:
    folded = unicodedata.normalize("NFKD", title)
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    folded = re.sub(r"[^\w\s]", " ", folded.lower(), flags=re.UNICODE)
    return re.sub(r"\s+", " ", folded).strip()


class PadInfo:
    """Minimal pad shape the similarity logic needs."""

    def __init__(self, pad_id, title, folder=None, tags=None, source_url=None):
        self.id = str(pad_id)
        self.title = title or ""
        self.folder = folder
        self.tags = list(tags or [])
        self.source_url = source_url

    def summary(self) -> dict:
        return {
            "pad_id": self.id,
            "title": self.title,
            "folder": self.folder,
            "tags": self.tags,
            "source_url": self.source_url,
        }


def find_duplicates(
    pads: list[PadInfo],
    centroids: dict[str, list[float]],
    threshold: float = DUPLICATE_THRESHOLD,
    limit: int = 50,
) -> list[dict]:
    """Pairs that look like the same content captured twice."""
    pairs: dict[tuple[str, str], dict] = {}

    def record(a: PadInfo, b: PadInfo, reason: str, score: Optional[float]):
        key = tuple(sorted((a.id, b.id)))
        existing = pairs.get(key)
        if existing is None or (score or 0) > (existing["score"] or 0):
            pairs[key] = {
                "a": a.summary(), "b": b.summary(),
                "reason": reason, "score": round(score, 3) if score is not None else None,
            }

    by_source: dict[str, list[PadInfo]] = defaultdict(list)
    by_title: dict[str, list[PadInfo]] = defaultdict(list)
    for pad in pads:
        if pad.source_url:
            by_source[canonical_url(pad.source_url)].append(pad)
        title = normalize_title(pad.title)
        if title:
            by_title[title].append(pad)
    for group in by_source.values():
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                record(a, b, "same_source", None)
    for group in by_title.values():
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                record(a, b, "same_title", None)

    by_id = {p.id: p for p in pads}
    kept, near_pairs = pairwise_above(
        [p.id for p in pads if p.id in centroids], centroids, threshold
    )
    for i, j, score in near_pairs:
        record(by_id[kept[i]], by_id[kept[j]], "near_duplicate", score)

    return sorted(
        pairs.values(),
        key=lambda p: (p["score"] is None, -(p["score"] or 0)),
    )[:limit]


def suggest_clusters(
    pads: list[PadInfo],
    centroids: dict[str, list[float]],
    threshold: float = CLUSTER_THRESHOLD,
    min_size: int = 3,
    limit: int = 10,
) -> list[dict]:
    """Groups of >=min_size ungrouped, mutually similar pads.

    Connected components over threshold edges; the suggested folder
    name comes from shared tags, else the most common title token.
    """
    ungrouped = [p for p in pads if not p.folder and p.id in centroids]
    parent = {p.id: p.id for p in ungrouped}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    kept, pairs = pairwise_above(
        [p.id for p in ungrouped], centroids, threshold
    )
    for i, j, _score in pairs:
        parent[find(kept[i])] = find(kept[j])

    groups: dict[str, list[PadInfo]] = defaultdict(list)
    for pad in ungrouped:
        groups[find(pad.id)].append(pad)

    clusters = []
    for group in groups.values():
        if len(group) < min_size:
            continue
        tag_counts = Counter(tag for p in group for tag in p.tags)
        shared = [t for t, c in tag_counts.most_common() if c >= 2]
        if shared:
            name = shared[0]
        else:
            tokens = Counter(
                tok for p in group
                for tok in normalize_title(p.title).split() if len(tok) > 3
            )
            name = tokens.most_common(1)[0][0].capitalize() if tokens else "Projet"
        clusters.append({
            "suggested_folder": name,
            "shared_tags": shared[:5],
            "pads": [p.summary() for p in group],
        })
    return sorted(clusters, key=lambda c: -len(c["pads"]))[:limit]
