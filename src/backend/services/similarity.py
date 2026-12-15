"""Pad-to-pad similarity: duplicates + cluster suggestions (#122).

Centroid cosine over stored chunk embeddings (pure Python, no Ollama
call). Suggestions only — nothing here moves, merges or deletes a pad;
the user confirms every action in the UI.

Thresholds are deliberately conservative: a false "duplicate" is
worse than a missed one. Exact source_url / normalized-title matches
are reported separately from semantic near-duplicates.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict
from typing import Iterable, Optional

from services.provenance import canonical_url

DUPLICATE_THRESHOLD = 0.92   # centroid cosine: near-copy territory
CLUSTER_THRESHOLD = 0.72     # mutually similar enough to suggest a folder
MAX_PADS_SCANNED = 2000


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

    indexed = [p for p in pads if p.id in centroids]
    for i, a in enumerate(indexed):
        for b in indexed[i + 1:]:
            score = cosine(centroids[a.id], centroids[b.id])
            if score >= threshold:
                record(a, b, "near_duplicate", score)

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

    for i, a in enumerate(ungrouped):
        for b in ungrouped[i + 1:]:
            if cosine(centroids[a.id], centroids[b.id]) >= threshold:
                parent[find(a.id)] = find(b.id)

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
