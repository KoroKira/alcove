"""Folder compiler (#500): deterministic, extractive, citation-first.

Every "affirmation" in the compiled briefing IS a verbatim excerpt of a
source pad in the chosen folder -- never a paraphrase, never an LLM
guess. Composition reuses the same lexical building blocks as the
Cmd+K sourced answer (#467, ``services/sourced_answer.py`` /
``services/hybrid_search.py``): no model runs here, client or server
side, so a dummy fixture compiles deterministically with no network
and no Ollama. A plan section whose terms surface no passage in the
folder's own document pads becomes an explicit hole; it is never
silently dropped or guessed at, and it is computed here -- the caller
cannot talk a section out of being a hole by mislabeling it.

Contradictions are a narrow, explicit heuristic, not a general
detector: two validated passages in the same section, from two
different pads, each naming a number, where those numbers disagree
(e.g. "budget : 5 000 €" here, "budget : 12 000 €" there). A
semantic/general contradiction detector needs judgement this module
deliberately does not attempt -- see REPORT.md.
"""
from __future__ import annotations

import re
from typing import Optional

from typing_extensions import TypedDict

from services.hybrid_search import accent_regex, matched_terms, query_terms

MAX_PADS = 60
MAX_SECTIONS = 12
MAX_SECTION_TITLE_CHARS = 120
MAX_CITATIONS_PER_SECTION = 5
MIN_COVERAGE = 0.5
PAD_CONTENT_CHAR_CAP = 20_000
EXCERPT_CHARS = 280
ANCHOR_CONTEXT_CHARS = 80

_NUMBER_RE = re.compile(r"\d[\d \u00a0.,]*\d|\d")
_SEP_RE = re.compile(r"[ \u00a0.,]")


class SourcePad(TypedDict):
    id: str
    title: str
    content: str


class Citation(TypedDict):
    pad_id: str
    pad_title: str
    quote: str
    prefix: str
    suffix: str
    start: int
    end: int


class Bullet(TypedDict):
    citation: Citation


def _widen_to_word_boundary(content: str, start: int, end: int) -> tuple[int, int]:
    while start > 0 and content[start - 1].isalnum():
        start -= 1
    while end < len(content) and content[end].isalnum():
        end += 1
    return start, end


def _best_window(content: str, term_keys: list) -> Optional[tuple[int, int]]:
    """First window of ``content`` (verbatim) around a hit on any of
    ``term_keys``, bounded to ``EXCERPT_CHARS`` and widened to word
    boundaries so the quote never starts or ends mid-word."""
    pattern = "|".join(accent_regex(t) for t in term_keys)
    if not pattern:
        return None
    match = re.search(pattern, content, re.IGNORECASE)
    if match is None:
        return None
    pad = max(0, (EXCERPT_CHARS - (match.end() - match.start())) // 2)
    start = max(0, match.start() - pad)
    end = min(len(content), match.end() + pad)
    return _widen_to_word_boundary(content, start, end)


def _build_citation(pad: SourcePad, start: int, end: int) -> Citation:
    content = pad["content"]
    return {
        "pad_id": pad["id"],
        "pad_title": pad["title"],
        "quote": content[start:end],
        "prefix": content[max(0, start - ANCHOR_CONTEXT_CHARS):start],
        "suffix": content[end:end + ANCHOR_CONTEXT_CHARS],
        "start": start,
        "end": end,
    }


def _first_number(text: str) -> Optional[str]:
    match = _NUMBER_RE.search(text)
    if match is None:
        return None
    return _SEP_RE.sub("", match.group(0))


def _detect_contradiction(title: str, bullets: list[Bullet]) -> Optional[dict]:
    """Two bullets, two pads, two disagreeing numbers -- see module
    docstring for why this stays a narrow heuristic."""
    numbered = []
    for bullet in bullets:
        citation = bullet["citation"]
        value = _first_number(citation["quote"])
        if value:
            numbered.append((citation["pad_id"], value, citation))
    distinct_pads = {pad_id for pad_id, _, _ in numbered}
    distinct_values = {value for _, value, _ in numbered}
    if len(distinct_pads) < 2 or len(distinct_values) < 2:
        return None
    return {"section": title, "citations": [c for _, _, c in numbered]}


def _compile_section(title: str, pads: list[SourcePad]) -> tuple[dict, Optional[dict]]:
    terms = query_terms(title)
    bullets: list[Bullet] = []
    if terms:
        candidates = []
        for pad in pads:
            content = pad["content"]
            if not content:
                continue
            hits = matched_terms(content, terms)
            coverage = len(hits) / len(terms)
            if coverage < MIN_COVERAGE:
                continue
            window = _best_window(content, hits)
            if window is None:
                continue
            candidates.append((coverage, pad["title"], pad, window))
        # Highest coverage first, stable tie-break by title for determinism.
        candidates.sort(key=lambda c: (-c[0], c[1]))
        seen_pads: set[str] = set()
        for _coverage, _title, pad, (start, end) in candidates:
            if pad["id"] in seen_pads:
                continue
            seen_pads.add(pad["id"])
            bullets.append({"citation": _build_citation(pad, start, end)})
            if len(bullets) >= MAX_CITATIONS_PER_SECTION:
                break
    section = {
        "title": title,
        "status": "ok" if bullets else "hole",
        "bullets": bullets,
    }
    contradiction = _detect_contradiction(title, bullets) if len(bullets) >= 2 else None
    return section, contradiction


def compile_sections(pads: list[SourcePad], plan: list[str]) -> dict:
    """Pure, deterministic compilation: no DB, no network, no model.

    ``pads`` is already the bounded, access-checked, document-only set
    the caller may read (``application.folder_compile`` builds it);
    this function only bounds the *plan* and each pad's content length
    so a pathological input still cannot cost more than a fixed amount
    of work.
    """
    clean_plan = [p.strip()[:MAX_SECTION_TITLE_CHARS] for p in plan if p and p.strip()]
    sections_truncated = len(clean_plan) > MAX_SECTIONS
    clean_plan = clean_plan[:MAX_SECTIONS]

    pads_truncated = len(pads) > MAX_PADS
    bounded_pads: list[SourcePad] = [
        {"id": p["id"], "title": p["title"], "content": (p["content"] or "")[:PAD_CONTENT_CHAR_CAP]}
        for p in pads[:MAX_PADS]
    ]

    sections = []
    holes = []
    contradictions = []
    for title in clean_plan:
        section, contradiction = _compile_section(title, bounded_pads)
        sections.append(section)
        if section["status"] == "hole":
            holes.append(title)
        if contradiction:
            contradictions.append(contradiction)

    cited_pad_ids = {
        bullet["citation"]["pad_id"]
        for section in sections
        for bullet in section["bullets"]
    }
    return {
        "plan": clean_plan,
        "sections": sections,
        "holes": holes,
        "contradictions": contradictions,
        "coverage": {
            "sections_cited": len(clean_plan) - len(holes),
            "sections_total": len(clean_plan),
        },
        "pads_considered": len(bounded_pads),
        "pads_cited": len(cited_pad_ids),
        "pads_truncated": pads_truncated,
        "sections_truncated": sections_truncated,
    }
