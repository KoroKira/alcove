"""Sourced answers for Cmd+K (#467).

Extractive and deterministic by design: the answer is composed only
of passages retrieved from pads the caller can read (lexical RAG
half, coverage >= 50% of the query terms) and from embedded PDF/DOCX
attachments (#466, parent pad decides visibility). No LLM runs
server-side, nothing is written, and when no passage covers at least
half the query terms the answer is an explicit refusal instead of a
guess. Every passage carries a clickable citation back to its pad
(plus the PDF page / DOCX section for attachments).

Bounds (fluidity): at most MAX_CITATIONS passages, excerpts capped,
candidate sets are already bounded upstream (lexical: 500 chunks /
50 pads; attachments: per-term limit), composition is a bounded
nlargest over those candidates, never library-proportional.
"""

from __future__ import annotations

import heapq
import re

MAX_CITATIONS = 5
MAX_EXCERPT_CHARS = 320
MIN_COVERAGE = 0.5
MAX_ATTACHMENT_TERMS = 6
# Question words carry no topic: counting "quel" toward coverage let
# a stranger's unrelated pads answer a question whose distinctive
# term they never contained (dummy proof 2026-12-28). They are
# dropped before retrieval; long terms (>= 8 chars, identifiers,
# names) become anchors a citation must actually contain.
_QUESTION_WORDS = frozenset(
    "quel quelle quels quelles comment pourquoi quand combien "
    "what which where when why how who whom whose".split()
)
ANCHOR_MIN_LEN = 8

_DATA_URI_RE = re.compile(r"data:[^\s)]{40,}")
_WS_RE = re.compile(r"\s+")


def _clean_excerpt(text: str) -> str:
    text = _DATA_URI_RE.sub(" ", text or "")
    text = _WS_RE.sub(" ", text).strip(" #>*`-")
    if len(text) > MAX_EXCERPT_CHARS:
        cut = text[:MAX_EXCERPT_CHARS]
        boundary = cut.rfind(" ")
        text = (cut[:boundary] if boundary > 0 else cut).rstrip() + "…"
    return text


def compose_answer(query: str, terms: dict, pad_hits: list, attachment_hits: list) -> dict:
    """Compose the sourced answer from already-authorized hits.

    ``pad_hits``: lexical matches ({pad_id, pad_name, chunk_text,
    score=term coverage}). ``attachment_hits``: #466 hits merged by
    the caller with a ``coverage`` field (share of query terms the
    same attachment chunk matched). Hits below MIN_COVERAGE never
    become citations: a weak source is reported as insufficient,
    not dressed up as an answer.
    """
    # Rank raw hits by coverage first and clean excerpts only for a
    # bounded pool: cleaning 100k excerpts cost ~1 s in the bench,
    # ranking them is milliseconds. Upstream bounds make the pool
    # generous (50 pads + 48 attachment hits max in production).
    pad_hits = heapq.nlargest(200, pad_hits or [],
                              key=lambda h: float(h.get("score") or 0))
    attachment_hits = heapq.nlargest(
        200, attachment_hits or [],
        key=lambda h: float(h.get("coverage") or 0))
    candidates = []
    seen = set()
    for hit in pad_hits:
        coverage = float(hit.get("score") or 0)
        excerpt = _clean_excerpt(hit.get("chunk_text") or "")
        key = (str(hit.get("pad_id")), excerpt[:80])
        if coverage < MIN_COVERAGE or not excerpt or key in seen:
            continue
        seen.add(key)
        candidates.append({
            "kind": "pad",
            "pad_id": str(hit.get("pad_id")),
            "pad_name": hit.get("pad_name") or "",
            "attachment_name": None,
            "page": None,
            "section": None,
            "excerpt": excerpt,
            "coverage": round(coverage, 4),
        })
    for hit in attachment_hits:
        coverage = float(hit.get("coverage") or 0)
        excerpt = _clean_excerpt(hit.get("excerpt") or "")
        key = (str(hit.get("pad_id")), hit.get("attachment_name"),
               hit.get("page"), hit.get("section"), excerpt[:80])
        if coverage < MIN_COVERAGE or not excerpt or key in seen:
            continue
        seen.add(key)
        candidates.append({
            "kind": "attachment",
            "pad_id": str(hit.get("source_pad_id") or hit.get("pad_id")),
            "pad_name": hit.get("pad_name") or "",
            "attachment_name": hit.get("attachment_name"),
            "page": hit.get("page"),
            "section": hit.get("section"),
            "excerpt": excerpt,
            "coverage": round(coverage, 4),
        })

    anchors = {t: terms[t] for t in terms if len(t) >= ANCHOR_MIN_LEN}
    if anchors:
        from services.hybrid_search import matched_terms

        candidates = [
            c for c in candidates
            if matched_terms(
                f"{c['pad_name']} {c['attachment_name'] or ''} {c['excerpt']}",
                anchors,
            )
        ]
    top = heapq.nlargest(MAX_CITATIONS, candidates, key=lambda c: c["coverage"])
    citations = [{"n": i + 1, **c} for i, c in enumerate(top)]
    return {
        "status": "ok" if citations else "insufficient",
        "query": (query or "")[:500],
        "terms": sorted(terms.keys()) if terms else [],
        "citations": citations,
    }


async def sourced_answer(session, user_id, query: str, workspace_id=None, *, filters=None) -> dict:
    """Retrieve (readable pads + attachments only) and compose."""
    from services.attachment_search import search_attachments
    from services.hybrid_search import query_terms

    query = (query or "").strip()[:500]
    terms = {t: v for t, v in query_terms(query).items()
             if t not in _QUESTION_WORDS}
    if not terms:
        return compose_answer(query, terms, [], [])

    from routers.ai.rag import _lexical_matches

    # Lexical half recomputes its terms from the text: hand it the
    # question words already removed so coverage means the same
    # thing on both sides.
    options = {"predicate": filters.predicate(user_id)} if filters else {}
    pad_hits = []
    if not filters or filters.kind != "attachment":
        pad_hits = await _lexical_matches(
            session, user_id, workspace_id, " ".join(sorted(terms)), **options)
    if filters and filters.kind and filters.kind != "attachment":
        return compose_answer(query, terms, pad_hits, [])

    # Attachments: #466 search is substring-based, so probe the most
    # distinctive terms (longest first, bounded) and merge hits of
    # the same chunk; coverage = share of terms that chunk matched.
    probe_terms = sorted(terms, key=len, reverse=True)[:MAX_ATTACHMENT_TERMS]
    merged: dict = {}
    for term in probe_terms:
        if filters and len(term) < 3:
            continue
        for hit in await search_attachments(
            session, user_id, term, limit=8, workspace_id=workspace_id, **options
        ):
            key = (hit["pad_id"], hit["attachment_name"], hit["page"],
                   hit["section"])
            entry = merged.setdefault(key, {**hit, "_terms": set()})
            entry["_terms"].add(term)
    attachment_hits = [
        {**{k: v for k, v in e.items() if k != "_terms"},
         "coverage": len(e["_terms"]) / len(terms)}
        for e in merged.values()
    ]
    return compose_answer(query, terms, pad_hits, attachment_hits)
