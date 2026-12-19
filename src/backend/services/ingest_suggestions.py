"""Ingest-time suggestions (lot B): folder/cluster + tags, suggestions only.

When a capture/ingest lands, Alcove proposes — it never applies:

- a folder, when a nearby cluster already exists among the owner's pads
  (semantic neighbours over the stored chunk-embedding centroids from
  #127, with an honest lexical fallback when no embedding is available);
- tags the user already uses (mentioned in the content, or carried by
  the neighbouring pads), plus hashtags present in the source itself.

Nothing here writes, moves, merges or deletes anything, and no score is
invented: neighbour similarity is the real centroid cosine (or a plain
token overlap, labelled as such), shown so the user can judge.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Optional

from services.similarity import (
    CLUSTER_THRESHOLD, PAIRWISE_BLOCK_ROWS, PadInfo, centroid,
    normalize_title,
)

# A folder is only suggested from a cluster, never from a single pad:
# one neighbour is an anecdote, two agreeing neighbours are a pattern.
MIN_CLUSTER_NEIGHBOURS = 2
MAX_NEIGHBOURS = 5
MAX_TAG_SUGGESTIONS = 5
# Lexical fallback threshold: share of the neighbour's title/tag tokens
# also present in the candidate. Conservative on purpose.
LEXICAL_THRESHOLD = 0.5

_STOPWORDS = {
    "the", "and", "for", "with", "from", "this", "that", "les", "des",
    "une", "dans", "pour", "avec", "sur", "par", "aux", "est", "sont",
    "qui", "que", "plus", "pas", "source", "transcript", "transcription",
}


def tokens(text: str) -> set[str]:
    return {
        tok for tok in normalize_title(text or "").split()
        if len(tok) > 3 and tok not in _STOPWORDS
    }


def semantic_neighbours(
    pads: list[PadInfo],
    centroids: dict[str, list[float]],
    query_vector: Optional[list[float]],
    threshold: float = CLUSTER_THRESHOLD,
) -> list[dict]:
    """Owner pads whose centroid is close to the candidate's embedding."""
    if not query_vector:
        return []
    query = centroid([query_vector])
    if query is None:
        return []
    # Blocked matrix-vector product (lot C): centroids arrive bounded
    # (SQL avg / streamed accumulation, at most MAX_PADS_SCANNED pads)
    # and are scored a block at a time instead of one Python dot
    # product per pad. Same scores, same order: pads order is kept
    # and the sort below is stable, exactly like the legacy loop.
    # Centroids of another dimension scored 0.0 in the legacy cosine,
    # below any positive threshold, so they are skipped here.
    import numpy as np

    scored = []
    dim = len(query)
    query_vec = np.asarray(query, dtype=np.float64)
    indexed = [
        pad for pad in pads
        if centroids.get(pad.id) is not None and len(centroids[pad.id]) == dim
    ]
    for start in range(0, len(indexed), PAIRWISE_BLOCK_ROWS):
        block_pads = indexed[start:start + PAIRWISE_BLOCK_ROWS]
        matrix = np.asarray(
            [centroids[pad.id] for pad in block_pads], dtype=np.float64
        )
        for pad, score in zip(block_pads, (matrix @ query_vec).tolist()):
            if score >= threshold:
                scored.append(
                    {"pad": pad, "score": round(score, 3), "basis": "semantic"}
                )
    return sorted(scored, key=lambda n: -n["score"])[:MAX_NEIGHBOURS]


def lexical_neighbours(
    pads: list[PadInfo], title: str, content: str,
    threshold: float = LEXICAL_THRESHOLD,
) -> list[dict]:
    """Fallback when embeddings are unavailable: title/tag token overlap.

    The candidate side is title + the start of the content; the pad side
    is its title, tags and folder. Labelled ``lexical`` so the UI never
    presents it as semantic similarity.
    """
    candidate = tokens(title) | tokens((content or "")[:4000])
    if not candidate:
        return []
    scored = []
    for pad in pads:
        pad_tokens = tokens(pad.title) | tokens(" ".join(pad.tags)) | tokens(pad.folder or "")
        if len(pad_tokens) < 2:
            continue
        overlap = len(candidate & pad_tokens) / len(pad_tokens)
        if overlap >= threshold:
            scored.append({"pad": pad, "score": round(overlap, 3), "basis": "lexical"})
    return sorted(scored, key=lambda n: -n["score"])[:MAX_NEIGHBOURS]


def suggest_folder(neighbours: list[dict]) -> Optional[dict]:
    """Folder proposal from a neighbour cluster, or None.

    Majority folder among >=2 neighbours wins; an ungrouped cluster gets
    a proposed name from its shared tags (same naming rule as
    ``suggest_clusters`` in #127), else the most common title token.
    """
    if len(neighbours) < MIN_CLUSTER_NEIGHBOURS:
        return None
    pads = [n["pad"] for n in neighbours]
    folders = Counter(p.folder for p in pads if p.folder)
    if folders:
        folder, count = folders.most_common(1)[0]
        if count >= MIN_CLUSTER_NEIGHBOURS:
            return {"folder": folder, "is_new": False, "support": count}
    if len(pads) >= 3 and not folders:
        tag_counts = Counter(tag for p in pads for tag in p.tags)
        shared = [t for t, c in tag_counts.most_common() if c >= 2]
        if shared:
            return {"folder": shared[0], "is_new": True, "support": len(pads)}
        title_tokens = Counter(
            tok for p in pads for tok in tokens(p.title)
        )
        if title_tokens:
            name = title_tokens.most_common(1)[0][0].capitalize()
            return {"folder": name, "is_new": True, "support": len(pads)}
    return None


def suggest_tags(
    pads: list[PadInfo], neighbours: list[dict], title: str, content: str,
) -> list[dict]:
    """Tag proposals grounded in the user's own vocabulary.

    Priority: existing tags literally mentioned in the candidate, then
    tags carried by neighbouring pads, then hashtags from the source.
    Each carries its reason; the user accepts or drops every chip.
    """
    haystack = f" {normalize_title(title)} {normalize_title((content or '')[:8000])} "
    existing = Counter(tag for p in pads for tag in p.tags)
    suggestions: dict[str, dict] = {}

    def add(tag: str, reason: str) -> None:
        key = tag.strip().lower()
        if key and key not in suggestions and len(key) <= 50:
            suggestions[key] = {"tag": key, "reason": reason}

    for tag, _count in existing.most_common():
        needle = normalize_title(tag.replace("-", " ").replace("_", " "))
        if needle and f" {needle} " in haystack:
            add(tag, "mentioned")
    neighbour_tags = Counter(tag for n in neighbours for tag in n["pad"].tags)
    for tag, _count in neighbour_tags.most_common():
        add(tag, "neighbour")
    for hashtag in re.findall(r"#([\w-]{2,50})", content or "", flags=re.UNICODE):
        add(hashtag, "hashtag")
    return list(suggestions.values())[:MAX_TAG_SUGGESTIONS]


def build_suggestions(
    pads: list[PadInfo],
    centroids: dict[str, list[float]],
    title: str,
    content: str,
    query_vector: Optional[list[float]] = None,
) -> dict:
    """Full suggestion payload for one candidate. Pure, no I/O."""
    neighbours = semantic_neighbours(pads, centroids, query_vector)
    if not neighbours:
        neighbours = lexical_neighbours(pads, title, content)
    return {
        "folder": suggest_folder(neighbours),
        "tags": suggest_tags(pads, neighbours, title, content),
        "neighbours": [
            {
                **n["pad"].summary(),
                "similarity": n["score"],
                "basis": n["basis"],
            }
            for n in neighbours
        ],
        "basis": neighbours[0]["basis"] if neighbours else None,
    }
