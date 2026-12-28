"""Pure content matching used by workspace-wide pad search."""

import re
from types import SimpleNamespace

from services.hybrid_search import accent_regex, fold
from services.rag_indexer import extract_text_from_pad


# Match before excerpt slicing removes the line structure. Keep metadata
# searchable, but never put it in the displayed snippet.
_HEADER = re.compile(
    r"\A\s*(?:---[ \t]*\r?\n(?=[\w.-]+:).*?^---[ \t]*\r?$"
    r"|title:[^\n]*\ntags:[^\n]*\n(?:[ \t]*-[^\n]*\n)*createdAt:[^\n]*)\s*",
    re.MULTILINE | re.DOTALL,
)


def match_pad(pad_type: str, data, display_name: str, query: str):
    """Return a title/content match and small excerpts for one pad."""
    if pad_type == "sync_block":
        # #464: synced-block sources are excluded from search whole,
        # title included (they are fragments, not library pads).
        return None
    data = data if isinstance(data, dict) else {}
    needle = re.compile(accent_regex(fold(query)), re.IGNORECASE)
    matches = []
    if pad_type == "canvas":
        elements = data.get("elements", [])
        if isinstance(elements, list):
            for element in elements:
                if not isinstance(element, dict):
                    continue
                label = element.get("label")
                text = element.get("text", "")
                if not text and isinstance(label, dict):
                    text = label.get("text", "")
                if isinstance(text, str) and needle.search(text):
                    matches.append({
                        "element_id": element.get("id", ""),
                        "text": text[:60],
                        "excerpt": text[:120],
                    })
                    if len(matches) == 5:
                        break
    else:
        content = extract_text_from_pad(SimpleNamespace(pad_type=pad_type, data=data))
        hit = needle.search(content)
        if hit:
            idx = hit.start()
            header = _HEADER.match(content) if pad_type == "document" else None
            if header:
                content = content[header.end():]
                idx = max(0, idx - header.end())
            # Snap the window to word boundaries: a raw idx-40 cut used
            # to start excerpts mid-word ("s Passer chez le primeur…").
            start = max(0, idx - 40)
            if start > 0 and not content[start - 1].isspace():
                boundary = content.find(" ", start, idx)
                if boundary != -1:
                    start = boundary + 1
            end = min(len(content), idx + 80)
            if end < len(content) and not content[end].isspace():
                boundary = content.rfind(" ", idx, end)
                if boundary > idx:
                    end = boundary
            excerpt = content[start:end].replace("\n", " ").strip()
            if start > 0:
                excerpt = f"…{excerpt}"
            if end < len(content):
                excerpt = f"{excerpt}…"
            matches.append({
                "element_id": "",
                "text": content[idx:idx + 60],
                "excerpt": excerpt,
            })

    name_match = needle.search(display_name or "") is not None
    if name_match or matches:
        return name_match, matches
    return None


# ---------------------------------------------------------------------------
# SQL prefilter (2026-12-19 perf lot)
#
# match_pad() above is the authoritative semantics: case-insensitive
# substring over the extracted text (or the title). Running it over every
# readable pad meant loading the whole library (5,320 pads, 1.39 GB of
# text on the real instance) into Python per query: 6.9-8.5 s measured.
#
# The fast path prefilters in PostgreSQL with a pg_trgm GIN index on
# lower(data::text) / lower(display_name), then verifies the surviving
# candidates with match_pad() unchanged. That is only sound when every
# pad match_pad() would accept is guaranteed to contain the query as a
# substring of lower(data::text) (or of the lower-cased title):
#
# * JSONB text output escapes `"` and `\\` and control characters, so a
#   query containing them may match the extracted text without appearing
#   verbatim in data::text;
# * extraction synthesises "label: value" joins (database cells, kanban
#   custom fields) and joins parts with newlines, so a query containing
#   ": " (or a newline) may match text that is not in the JSON;
# * numeric cells are stringified by Python (100.0 -> "100.0") while
#   JSONB may store the same number as 100, so a trailing ".0" query may
#   match only the Python rendering;
# * a trigram index needs at least 3 characters to prune anything.
#
# Queries outside the safe set used to keep the legacy full scan
# (every readable pad's ``data`` loaded into RAM, verified on the
# event loop). Since the 2026-12-19 robustness lot they are bounded
# instead: unsafe_prefilter_fragments() below derives substrings
# that any match_pad() hit must contain in the materialized
# search_text, candidates are verified in small batches off the
# event loop, and verification stops at the caller's limit. The
# safe alphabet is Latin-1 letters (French/English text, where
# Python and PostgreSQL lower() agree) plus common punctuation
# that JSON does not escape.
_SAFE_QUERY_RE = re.compile(r"^[a-z0-9\u00e0-\u00ff\u0153\u0178 '\u2019`\-_.,;:!?()\[\]{}<>@#%&*+=/|~^$\u00ab\u00bb]+$")
_TRAILING_DOT_ZERO_RE = re.compile(r"\d\.0+(?!\d)")


def prefilter_safe(query: str) -> bool:
    """True when the trigram SQL prefilter cannot lose a match_pad hit.

    ``query`` must already be stripped and lower-cased (search() does).
    """
    if len(query) < 3:
        return False
    if ": " in query or _TRAILING_DOT_ZERO_RE.search(query):
        return False
    return bool(_SAFE_QUERY_RE.match(query))


def like_pattern(query: str) -> str:
    """Substring LIKE pattern for ``query`` with wildcards escaped."""
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# Characters a fragment may contain: the safe alphabet minus ':' and
# '.', which extraction can synthesise ("label: value" joins, the
# ".0" of a Python float rendering) so a fragment must never span
# them. Everything else unsafe (quotes, backslash, control
# characters, characters outside Latin-1) is a fragment boundary
# too: JSON escapes it or lower() may disagree on it, so it cannot
# be trusted verbatim in search_text, but the text on either side
# of it is stored verbatim.
_FRAGMENT_CHAR_RE = re.compile(
    r"[a-z0-9\u00e0-\u00ff\u0153\u0178 '\u2019`\-_,;!?()\[\]{}<>@#%&*+=/|~^$\u00ab\u00bb]+"
)
# A scientific-notation rendering (str(1e16) == "1e+16") shares no
# digit run with the JSON number, so no fragment of such a query is
# a trustworthy prefilter; the caller falls back to a bounded
# streaming scan for it.
_SCIENTIFIC_RE = re.compile(r"\d[eE][+-]\d")


def unsafe_prefilter_fragments(query: str) -> list[str]:
    """Substrings every match_pad() hit must contain in search_text.

    ``query`` must already be stripped and lower-cased. Splitting on
    every character extraction can synthesise or JSON can escape
    (``:`` of "label: value", ``.`` of "100.0", quotes, backslash,
    the newline joining extracted parts, non-Latin-1 characters)
    leaves fragments that are stored verbatim: document content in
    search_text as-is, other pad types inside the JSON text
    search_text lower-cases. A content hit therefore contains every
    fragment in search_text (a title-only hit is caught by the
    caller's title condition), so ``search_text LIKE fragment`` for
    all fragments is a superset prefilter, never a filter.

    Returns [] when no fragment survives (query is only separators,
    e.g. ": " or '""') or the query looks like a scientific float
    rendering; the caller then streams readable pads in bounded
    batches instead of loading the library.
    """
    if _SCIENTIFIC_RE.search(query):
        return []
    fragments = []
    for raw in _FRAGMENT_CHAR_RE.findall(query):
        fragment = raw.strip()
        if fragment and fragment not in fragments:
            fragments.append(fragment)
    return fragments
