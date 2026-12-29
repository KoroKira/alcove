"""Cited summary (#489): every bullet cites a verbatim source passage.

Ollama runs client-side only (Phase 3B architecture, see
``routers/ai/ollama_proxy.py`` and ``src/frontend/src/lib/aiPrompts.ts``):
the browser builds the prompt, calls the local model and proposes a
draft (bullet text + claimed quotes). This module is the only place
that *trusts* nothing from that draft: every claimed quote is checked
against the pad's own stored content (fetched server-side, never the
caller's copy) with a plain, exact substring search. A quote that
cannot be found verbatim never reaches a stored bullet -- the bullet
is dropped and counted as rejected, never silently paraphrased or
faked. A draft with zero valid citations composes to an explicit
``insufficient`` result, never an uncited summary.

Timestamps: a video/podcast pad's transcript is markdown content like
any other. When ingest already wrote `[MM:SS]`-style markers into the
content (video_report map-reduce), a validated quote naturally carries
them along in its prefix/suffix -- no special-casing needed. A pad
with no such markers simply cannot cite a timestamp; this module does
not invent one.
"""

from __future__ import annotations

from typing import Optional

from typing_extensions import TypedDict

MAX_BULLETS = 10
MAX_SHORT_BULLETS = 3
MAX_QUOTES_PER_BULLET = 3
MIN_QUOTE_CHARS = 6
MAX_QUOTE_CHARS = 400
MAX_BULLET_TEXT_CHARS = 300
ANCHOR_CONTEXT_CHARS = 80


class Citation(TypedDict):
    quote: str
    prefix: str
    suffix: str
    start: int
    end: int


class Bullet(TypedDict):
    text: str
    citations: list[Citation]


def locate_quote(content: str, quote: str) -> Optional[tuple[int, int]]:
    """First verbatim occurrence of ``quote`` in ``content``, or None.

    Bounded length (a one-word "quote" proves nothing; an
    unbounded one could swallow the whole document) and a plain
    substring search -- no normalisation, no fuzzy matching: the hard
    rule is that the excerpt exists verbatim, not approximately.
    """
    quote = (quote or "").strip()
    if not (MIN_QUOTE_CHARS <= len(quote) <= MAX_QUOTE_CHARS):
        return None
    if not content:
        return None
    start = content.find(quote)
    if start < 0:
        return None
    return start, start + len(quote)


def build_citation(content: str, start: int, end: int) -> Citation:
    """Anchor shape compatible with the frontend's comment-anchor system
    (``commentAnchors.ts``), so the same drift-tolerant re-location can
    reveal a citation even after the source pad is edited."""
    return {
        "quote": content[start:end],
        "prefix": content[max(0, start - ANCHOR_CONTEXT_CHARS):start],
        "suffix": content[end:end + ANCHOR_CONTEXT_CHARS],
        "start": start,
        "end": end,
    }


def validate_bullets(content: str, draft_bullets: list) -> tuple[list[Bullet], int]:
    """Validate each draft bullet's claimed quotes against ``content``.

    A bullet keeps only the citations whose quote is actually found
    (deduplicated by span); a bullet with zero surviving citations is
    dropped entirely and counted in ``rejected`` -- it never appears in
    the output carrying an invented or unverifiable citation.
    """
    validated: list[Bullet] = []
    rejected = 0
    for draft in draft_bullets[:MAX_BULLETS]:
        citations: list[Citation] = []
        seen_spans: set[tuple[int, int]] = set()
        for quote in draft.quotes[:MAX_QUOTES_PER_BULLET]:
            span = locate_quote(content, quote)
            if span is None or span in seen_spans:
                continue
            seen_spans.add(span)
            citations.append(build_citation(content, *span))
        text = (draft.text or "").strip()[:MAX_BULLET_TEXT_CHARS]
        if citations and text:
            validated.append({"text": text, "citations": citations})
        else:
            rejected += 1
    return validated, rejected


def compose_cited_summary(content: str, model: str, draft_bullets: list) -> dict:
    """Compose the stored summary shape from an unverified draft.

    ``status`` is ``"ok"`` only when at least one bullet survived
    verification; otherwise ``"insufficient"`` with empty short/detailed
    lists -- never a partially-faked summary. ``coverage`` counts
    bullets (cited vs. attempted), shown so the caller always sees how
    much of the draft was actually grounded.
    """
    content = content or ""
    total = len(draft_bullets[:MAX_BULLETS])
    validated, rejected = validate_bullets(content, draft_bullets)
    if not validated:
        return {
            "status": "insufficient",
            "model": (model or "")[:120],
            "short": [],
            "detailed": [],
            "coverage": {"cited": 0, "total": total},
            "rejected": rejected,
        }
    return {
        "status": "ok",
        "model": (model or "")[:120],
        "short": validated[:MAX_SHORT_BULLETS],
        "detailed": validated,
        "coverage": {"cited": len(validated), "total": total},
        "rejected": rejected,
    }
