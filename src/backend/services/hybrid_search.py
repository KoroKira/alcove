"""Hybrid (semantic + lexical) ranking for workspace search.

Pure CPU helpers, no I/O: the caller loads the rows and hands the work to a
thread pool. Why hybrid: a cosine-only ranking over a workspace dominated by a
bulk import (thousands of long, generic documents) lets those documents win on
vague similarity while the user's own short notes whose *title* names the exact
topic never surface. Exact words in a title, a tag or a folder are the
strongest relevance signal a personal knowledge base has, so they are fused
with the semantic rank instead of only being a fallback.

Fusion is a weighted sum of both signals normalised to [0, 1]. The lexical
score is scaled by the square of the query's *coverage* (share of the query's
IDF mass found in the pad), so a pad naming every word of the query beats a
long document that merely contains one common word of it. Plain rank fusion
(RRF) was tried first and is not enough: documents present in both rankings
with one incidental word still outrank a note that matches the whole query.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

LEXICAL_WEIGHT = 0.6      # nomic-style cosines are compressed (0.45-0.75): words decide ties
SEMANTIC_WEIGHT = 0.4
SEMANTIC_FLOOR = 0.3      # normalisation anchor for the fused semantic component
# A pad with no exact word in common needs a genuinely close cosine to be
# returned at all. Measured with nomic-embed-text (2026-12-17): unrelated
# French text scores 0.46-0.55 against a question (kanban boilerplate 0.51,
# a recipe 0.55), a paraphrase of the answer 0.70, the exact note 0.88.
# The old 0.3 floor sat below that noise band, so search/chat returned an
# unrelated pad instead of admitting there was no source. Exact-word
# matches are exempt: lexical > 0 always keeps the candidate.
SEMANTIC_ONLY_FLOOR = 0.6
TITLE_WEIGHT = 3.0
TAG_WEIGHT = 2.0          # tags and folder name
CONTENT_WEIGHT = 1.0

_WORD_RE = re.compile(r"[\w][\w\-./+]*", re.UNICODE)
# Very small FR/EN stop list: only words that carry no topic on their own.
_STOP = frozenset("""
a an and are as at be by de des du d en et for from in is it l la le les of on or
ou par pour que qui sur the to un une with au aux ce ces dans est se sa son ses
""".split())


def fold(text: str) -> str:
    """Lower-case and strip accents so "référentiel" matches "referentiel"."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def query_terms(query: str) -> dict[str, tuple[str, ...]]:
    """Distinct query words worth matching: folded key -> spellings to look for.

    Content is only lower-cased (folding megabytes of text per query is too
    slow), so each term is searched both as typed and without accents.
    """
    terms: dict[str, tuple[str, ...]] = {}
    for raw in _WORD_RE.findall((query or "").lower()):
        raw = raw.strip("-./+")
        key = fold(raw)
        if len(key) < 2 or key in _STOP or key in terms:
            continue
        terms[key] = tuple(dict.fromkeys((key, raw)))
        if len(terms) == 16:
            break
    return terms


def _contains(haystack: str, term: str) -> bool:
    """Whole-word match on an already folded haystack."""
    start = 0
    while True:
        idx = haystack.find(term, start)
        if idx == -1:
            return False
        before = haystack[idx - 1] if idx else " "
        end = idx + len(term)
        after = haystack[end] if end < len(haystack) else " "
        if not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_"):
            return True
        start = idx + 1


# Accent classes for building a regex from a folded term, so a SQL
# prefilter (PostgreSQL ~*) and the Python excerpt finder match "zèbre"
# when the query typed "zebre" and vice versa.
_ACCENT_CLASSES = {
    "a": "[aàâäáãå]", "c": "[cç]", "e": "[eéèêë]", "i": "[iíìîï]",
    "n": "[nñ]", "o": "[oóòôöõ]", "u": "[uúùûü]", "y": "[yýÿ]",
    "ae": "(?:ae|æ)", "oe": "(?:oe|œ)",
}


def accent_regex(term: str) -> str:
    """Case/accent-insensitive regex source for one folded query term."""
    out, i = [], 0
    while i < len(term):
        pair = term[i:i + 2]
        if pair in _ACCENT_CLASSES:
            out.append(_ACCENT_CLASSES[pair])
            i += 2
        else:
            out.append(_ACCENT_CLASSES.get(term[i], re.escape(term[i])))
            i += 1
    return "".join(out)


# Members of each accent class, for LIKE-variant expansion below.
_ACCENT_MEMBERS = {
    "a": "aàâäáãå", "c": "cç", "e": "eéèêë", "i": "iíìîï",
    "n": "nñ", "o": "oóòôöõ", "u": "uúùûü", "y": "yýÿ",
}


def _variant_count(text: str) -> int:
    count, i = 1, 0
    while i < len(text):
        pair = text[i:i + 2]
        if pair in ("ae", "oe"):
            count *= 2
            i += 2
        elif text[i] in _ACCENT_MEMBERS:
            count *= len(_ACCENT_MEMBERS[text[i]])
            i += 1
        else:
            i += 1
    return count


def _variants(text: str) -> list[str]:
    variants, i = [""], 0
    while i < len(text):
        pair = text[i:i + 2]
        if pair in ("ae", "oe"):
            options = [pair, "æ" if pair == "ae" else "œ"]
            i += 2
        elif text[i] in _ACCENT_MEMBERS:
            options = list(_ACCENT_MEMBERS[text[i]])
            i += 1
        else:
            options = [text[i]]
            i += 1
        variants = [v + o for v in variants for o in options]
    return variants


def accent_like_patterns(term: str, cap: int = 256) -> list[str] | None:
    """LIKE patterns prefiltering every accent spelling of a folded term.

    The live-text SQL prefilter used to be ``data::text ~* accent_regex``
    over the whole library: a sequential detoast+regex scan per query
    (seconds on 5,320 pads / 1.39 GB), and even with the pg_trgm index
    the regex form extracts only weak trigrams around the accent
    classes (measured on the fixture: bitmap candidate set = the whole
    table, 14 s recheck). Enumerating spellings as LIKE patterns on
    lower(data::text) gives the trigram index exact trigrams, but a
    whole term explodes combinatorially ("kubernetes" = 1,250 accent
    spellings). So enumerate the spellings of the cheapest 5-8 char
    window of the term instead: any pad containing the full term
    contains that window, so the prefilter stays a superset and the
    Python matched_terms() check remains authoritative. Returns None
    when even the cheapest window exceeds ``cap`` variants (caller
    falls back to the regex form, still on lower(data::text)).
    """
    if len(term) <= 8:
        windows = [term]
    else:
        windows = [
            term[i:i + n]
            for n in (8, 7, 6, 5)
            for i in range(len(term) - n + 1)
        ]
    # Cheapest expansion first; among equals prefer the longest window
    # (fewest false-positive candidates to verify).
    window = min(windows, key=lambda w: (_variant_count(w), -len(w)))
    if _variant_count(window) > cap:
        return None
    return [
        "%" + v.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        for v in _variants(window)
    ]


def matched_terms(text: str, terms: dict[str, tuple[str, ...]]) -> list[str]:
    """Query terms present as whole words in text (accent-insensitive).

    Unlike score_lexical's content pass this folds the text, so it is meant
    for the small prefiltered set of fresh/unindexed pads, not every chunk.
    """
    folded = fold(text)
    return [t for t in terms if _contains(folded, t)]


def excerpt_around(text: str, terms: dict[str, tuple[str, ...]], width: int = 1200) -> str:
    """Window of text around the first exact term hit (head if none)."""
    text = text or ""
    if len(text) <= width:
        return text
    pattern = "|".join(accent_regex(t) for t in terms) if terms else ""
    match = re.search(pattern, text, re.IGNORECASE) if pattern else None
    if match is None:
        return text[:width]
    start = max(0, match.start() - width // 3)
    return text[start:start + width]


@dataclass
class PadCandidate:
    """Everything the ranking knows about one readable pad."""
    pad_id: object
    title: str
    folder: Optional[str] = None
    tags: Sequence[str] = ()
    chunks: list = field(default_factory=list)       # [(chunk_text, embedding)]
    # Lot C streamed aggregates: when chunks were scored batch by
    # batch from a cursor instead of materialised, only these bounded
    # per-pad results survive (content terms are capped by the query
    # term count, best chunk is one text). score_lexical reads them
    # exactly like the chunk list they summarise.
    content_terms: set = field(default_factory=set)
    content_best_chunk: Optional[str] = None
    content_best_hits: int = 0
    chunks_streamed: bool = False
    exact_text: Optional[str] = None                 # live-text excerpt (fresh/stale pad)
    semantic: float = 0.0
    best_chunk: Optional[str] = None
    lexical: float = 0.0
    matched_terms: list = field(default_factory=list)
    score: float = 0.0


def aggregate_chunk_batch(candidates_by_id, rows, terms,
                          query_vec=None) -> None:
    """Fold one streamed batch of (pad_id, chunk_text, embedding) rows
    into per-candidate aggregates (lot C).

    Equivalent to appending every row to ``cand.chunks`` and later
    running ``score_semantic`` + the content pass of
    ``score_lexical``, but the batch is discarded afterwards: memory
    stays O(batch + candidates), never O(library chunks). Rows must
    arrive in the order the legacy load fed the scorers for
    best-chunk ties to break the same way (strict ``>`` keeps the
    first winner, here as there). ``terms`` may be empty (semantic
    only); ``query_vec`` may be None (lexical only). Semantic scores
    use the same float32 numpy cosine as ``score_semantic``.
    """
    rows = list(rows)
    if not rows:
        return
    if terms:
        for pad_id, text, _emb in rows:
            cand = candidates_by_id.get(pad_id)
            if cand is None:
                continue
            cand.chunks_streamed = True
            lowered = (text or "").lower()
            found = [
                t for t, forms in terms.items()
                if any(_contains(lowered, f) for f in forms)
            ]
            cand.content_terms.update(found)
            if len(found) > cand.content_best_hits:
                cand.content_best_chunk = text
                cand.content_best_hits = len(found)
    if query_vec:
        import numpy as np

        dim = len(query_vec)
        flat, owners = [], []
        for pad_id, text, emb in rows:
            cand = candidates_by_id.get(pad_id)
            if cand is None:
                continue
            cand.chunks_streamed = True
            if isinstance(emb, list) and len(emb) == dim:
                flat.append(emb)
                owners.append((cand, text))
        if not flat:
            return
        q = np.asarray(query_vec, dtype=np.float32)
        qn = float(np.linalg.norm(q))
        if qn == 0:
            return
        mat = np.asarray(flat, dtype=np.float32)
        norms = np.linalg.norm(mat, axis=1)
        norms[norms == 0] = np.inf
        sims = (mat @ q) / (norms * qn)
        for (cand, text), sim in zip(owners, sims.tolist()):
            if sim > cand.semantic:
                cand.semantic = sim
                cand.best_chunk = text


def score_semantic(q_vec: Sequence[float], candidates: Iterable[PadCandidate]) -> None:
    """Best cosine over each pad's chunks (one vectorised pass)."""
    import numpy as np

    flat_vectors, owners = [], []
    cands = list(candidates)
    dim = len(q_vec)
    for i, cand in enumerate(cands):
        for text, emb in cand.chunks:
            if isinstance(emb, list) and len(emb) == dim:
                flat_vectors.append(emb)
                owners.append((i, text))
    if not flat_vectors:
        return
    q = np.asarray(q_vec, dtype=np.float32)
    qn = float(np.linalg.norm(q))
    if qn == 0:
        return
    mat = np.asarray(flat_vectors, dtype=np.float32)
    norms = np.linalg.norm(mat, axis=1)
    norms[norms == 0] = np.inf
    sims = (mat @ q) / (norms * qn)
    for (i, text), sim in zip(owners, sims.tolist()):
        cand = cands[i]
        if sim > cand.semantic:
            cand.semantic = sim
            cand.best_chunk = text


def score_lexical(terms: dict[str, tuple[str, ...]], candidates: Iterable[PadCandidate]) -> None:
    """IDF-weighted word matches in title (x3), tags/folder (x2) and content."""
    cands = list(candidates)
    if not terms or not cands:
        return
    per_pad: list[dict[str, float]] = []
    df = {t: 0 for t in terms}
    for cand in cands:
        title = fold(cand.title)
        labels = fold(" ".join([cand.folder or "", *[t for t in (cand.tags or []) if isinstance(t, str)]]))
        hits: dict[str, float] = {}
        if cand.chunks_streamed:
            # Aggregates from the streamed pass (see
            # aggregate_chunk_batch): identical values to scanning
            # cand.chunks here, without holding every chunk.
            best_chunk = cand.content_best_chunk
            best_chunk_hits = cand.content_best_hits
            content_terms = set(cand.content_terms)
        else:
            best_chunk, best_chunk_hits = None, 0
            content_terms = set()
            for text, _emb in cand.chunks:
                lowered = (text or "").lower()
                found = [t for t, forms in terms.items() if any(_contains(lowered, f) for f in forms)]
                content_terms.update(found)
                if len(found) > best_chunk_hits:
                    best_chunk, best_chunk_hits = text, len(found)
        if cand.exact_text:
            # Live text of a fresh/stale pad: fold it (bounded, prefiltered
            # set) so an accentless query still matches accented content.
            found = matched_terms(cand.exact_text, terms)
            content_terms.update(found)
            if len(found) >= best_chunk_hits and found:
                best_chunk, best_chunk_hits = cand.exact_text, len(found)
        for term in terms:
            weight = 0.0
            if _contains(title, term):
                weight += TITLE_WEIGHT
            if _contains(labels, term):
                weight += TAG_WEIGHT
            if term in content_terms:
                weight += CONTENT_WEIGHT
            if weight:
                hits[term] = weight
                df[term] += 1
        if best_chunk is not None and (cand.best_chunk is None or best_chunk is cand.exact_text):
            cand.best_chunk = best_chunk
        per_pad.append(hits)
    n = len(cands)
    terms = list(terms)
    idf = {t: math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) for t in terms}
    total_idf = sum(idf.values()) or 1.0
    for cand, hits in zip(cands, per_pad):
        coverage = sum(idf[t] for t in hits) / total_idf
        cand.lexical = sum(idf[t] * w for t, w in hits.items()) * coverage * coverage
        cand.matched_terms = [t for t in terms if t in hits]


def fuse(candidates: Iterable[PadCandidate], top_k: int) -> list[PadCandidate]:
    """Weighted fusion of normalised semantic and lexical scores, best first."""
    cands = [c for c in candidates if c.semantic > SEMANTIC_ONLY_FLOOR or c.lexical > 0]
    if not cands:
        return []
    max_sem = max(c.semantic for c in cands)
    max_lex = max(c.lexical for c in cands)
    sem_span = max_sem - SEMANTIC_FLOOR
    for c in cands:
        sem = (c.semantic - SEMANTIC_FLOOR) / sem_span if sem_span > 0 and c.semantic > SEMANTIC_FLOOR else 0.0
        lex = c.lexical / max_lex if max_lex > 0 else 0.0
        c.score = SEMANTIC_WEIGHT * sem + LEXICAL_WEIGHT * lex
    cands.sort(key=lambda c: (-c.score, -c.lexical, -c.semantic))
    return cands[:top_k]
