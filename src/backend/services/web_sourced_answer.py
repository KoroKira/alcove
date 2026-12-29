"""Web-sourced chat answers (#508): extractive and citation-only.

Mirrors services/sourced_answer.py (#467) but over explicit
user-supplied URLs instead of the user's own pads: no search engine,
no external API, no account, no LLM. Each fetched page
(services/web_source_fetch.py, SSRF-hardened) is split into
paragraphs; a paragraph becomes a citation only when it covers at
least MIN_COVERAGE of the question's terms (same bound reused from
the library's sourced answer), with the excerpt taken verbatim from
the fetched text -- composition is pure term-coverage arithmetic,
deterministic and LLM-free, so it is directly testable with a mocked
fetcher. When no paragraph crosses the bound the answer is an
explicit refusal ("insufficient"), never a guess dressed up as a
summary.

Scope stays separate from the library on purpose: this module never
touches PadStore or any owner-scoped query, so a web answer can never
leak another user's pads, and the two citation lists (library via
sourced_answer, web via this module) are composed independently --
the caller is responsible for labelling and never merging them
silently.
"""
from __future__ import annotations

import heapq

from pydantic import BaseModel, ConfigDict, Field, field_validator

from services.hybrid_search import matched_terms, query_terms
from services.sourced_answer import (
    ANCHOR_MIN_LEN,
    MAX_CITATIONS,
    MIN_COVERAGE,
    _QUESTION_WORDS,
    _clean_excerpt,
)
from services.web_source_fetch import WEB_SOURCE_MAX_URLS, fetch_web_sources

MAX_PASSAGES_PER_SOURCE = 300
MAX_URL_CHARS = 2000


class WebSourcedQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=500)
    urls: list[str] = Field(min_length=1, max_length=WEB_SOURCE_MAX_URLS)

    @field_validator("urls")
    @classmethod
    def _valid_urls(cls, urls: list[str]) -> list[str]:
        cleaned = []
        for u in urls:
            u = (u or "").strip()
            if not u.startswith(("http://", "https://")) or len(u) > MAX_URL_CHARS:
                raise ValueError(
                    "URL http/https attendue (2000 caractères maximum)"
                )
            cleaned.append(u)
        return cleaned


def _split_passages(text: str) -> list[str]:
    """Paragraph-ish blocks: the web extractor already joins its
    block-level output with blank lines, so splitting on them recovers
    exactly those blocks without re-parsing anything."""
    parts = [p.strip() for p in (text or "").split("\n\n")]
    return [p for p in parts if p][:MAX_PASSAGES_PER_SOURCE]


def compose_web_answer(query: str, terms: dict, hits: list) -> dict:
    """Compose the web-sourced answer from already-fetched passage hits.

    ``hits``: [{url, title, accessed_at, passage, coverage}]. Same
    MIN_COVERAGE gate and MAX_CITATIONS bound as the library's
    sourced_answer.compose_answer -- a weak source is reported as
    insufficient, never dressed up as an answer.
    """
    hits = heapq.nlargest(200, hits or [], key=lambda h: float(h.get("coverage") or 0))
    candidates = []
    seen = set()
    for hit in hits:
        coverage = float(hit.get("coverage") or 0)
        excerpt = _clean_excerpt(hit.get("passage") or "")
        key = (hit.get("url"), excerpt[:80])
        if coverage < MIN_COVERAGE or not excerpt or key in seen:
            continue
        seen.add(key)
        candidates.append({
            "kind": "web",
            "url": hit.get("url") or "",
            "title": hit.get("title") or "",
            "accessed_at": hit.get("accessed_at"),
            "excerpt": excerpt,
            "coverage": round(coverage, 4),
        })

    anchors = {t: terms[t] for t in terms if len(t) >= ANCHOR_MIN_LEN}
    if anchors:
        candidates = [
            c for c in candidates
            if matched_terms(f"{c['title']} {c['excerpt']}", anchors)
        ]
    top = heapq.nlargest(MAX_CITATIONS, candidates, key=lambda c: c["coverage"])
    citations = [{"n": i + 1, **c} for i, c in enumerate(top)]
    return {
        "status": "ok" if citations else "insufficient",
        "query": (query or "")[:500],
        "terms": sorted(terms.keys()) if terms else [],
        "citations": citations,
    }


async def web_sourced_answer(urls: list[str], query: str) -> dict:
    """Fetch the given URLs (SSRF-hardened) and compose the cited answer."""
    query = (query or "").strip()[:500]
    terms = {t: v for t, v in query_terms(query).items() if t not in _QUESTION_WORDS}
    if not terms:
        return compose_web_answer(query, terms, [])

    sources = await fetch_web_sources(urls)
    hits = []
    for src in sources:
        if src["status"] != "ok":
            continue
        for passage in _split_passages(src["text"]):
            coverage = len(matched_terms(passage, terms)) / len(terms)
            if coverage >= MIN_COVERAGE:
                hits.append({
                    "url": src["url"],
                    "title": src["title"],
                    "accessed_at": src["accessed_at"],
                    "passage": passage,
                    "coverage": coverage,
                })
    result = compose_web_answer(query, terms, hits)
    # Full provenance of what was actually consulted (#508), independent
    # of whether it ended up cited: every supplied URL, when it was
    # fetched, and whether it is usable -- so a saved pad (#492) and the
    # UI can show exactly what was checked, not just what matched.
    result["sources"] = [
        {
            "url": src["url"],
            "title": src["title"],
            "accessed_at": src["accessed_at"],
            "status": src["status"],
        }
        for src in sources
    ]
    return result
