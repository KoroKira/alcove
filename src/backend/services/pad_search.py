"""Pure content matching used by workspace-wide pad search."""

import re
from types import SimpleNamespace

from services.rag_indexer import extract_text_from_pad


def match_pad(pad_type: str, data, display_name: str, query: str):
    """Return a title/content match and small excerpts for one pad."""
    data = data if isinstance(data, dict) else {}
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
                if isinstance(text, str) and query in text.lower():
                    matches.append({
                        "element_id": element.get("id", ""),
                        "text": text[:60],
                        "excerpt": text[:120],
                    })
                    if len(matches) == 5:
                        break
    else:
        content = extract_text_from_pad(SimpleNamespace(pad_type=pad_type, data=data))
        idx = content.lower().find(query)
        if idx != -1:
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

    name_match = query in (display_name or "").lower()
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
# Queries outside the safe set keep the legacy full scan: same results,
# same cost as before this lot. The safe alphabet is Latin-1 letters
# (French/English text, where Python and PostgreSQL lower() agree) plus
# common punctuation that JSON does not escape.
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
