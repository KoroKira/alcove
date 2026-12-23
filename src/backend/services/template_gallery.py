"""Starter-pad template gallery (issue #57).

Templates are plain JSON data files in ``src/backend/templates_data/`` so
the community can submit one by PR without touching code. Each file:

    {
      "id": "project-kanban",            // slug, unique
      "category": "project",             // project|study|research|productivity|personal
      "pad_type": "kanban",              // canvas|document|kanban|gantt|latex|database
      "title": {"fr": "...", "en": "...", ...},
      "description": {"fr": "...", "en": "...", ...},
      "tags": ["projet"],
      "data": { ... pad content, same shape as pads.data ... },
      "data_i18n": {"en": { ... }, "es": { ... }},            // optional
      "flashcards": [{"question": "...", "answer": "..."}],   // optional
      "flashcards_i18n": {"en": [...], "es": [...]}           // optional
    }

``data`` / ``flashcards`` are the French reference content;
``data_i18n`` / ``flashcards_i18n`` carry the same shape in other
locales (en/es for the shipped templates). Locales without a
variant fall back to the French content.

Cloning deep-copies the data, substitutes ``{{today}}`` / ``{{today+14d}}``
/ ``{{today-7d}}`` placeholders (so Gantt dates and due dates start at
clone time, not at authoring time) and regenerates every internal ``id``
(and references to it: dependencies, groupBy, database cell keys, field
ids) so a clone never shares identity with the template or another clone.
Nothing is written back to the template files.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import uuid
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates_data"

CATEGORIES = ("project", "study", "research", "productivity", "personal")
PAD_TYPES = ("canvas", "document", "kanban", "gantt", "latex", "database")
LOCALES = ("fr", "en", "de", "es", "zh-CN")

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
_DATE_PLACEHOLDER_RE = re.compile(r"\{\{today(?:([+-])(\d{1,4})d)?\}\}")


class TemplateError(ValueError):
    """A template data file does not match the documented schema."""


def _localized(value: Any, locale: str) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in (locale, locale.split("-")[0], "fr", "en"):
            text = value.get(key)
            if isinstance(text, str) and text.strip():
                return text
    return ""


def validate_template(raw: Any, source: str = "<template>") -> dict:
    """Validate one parsed template file; return it unchanged or raise."""
    if not isinstance(raw, dict):
        raise TemplateError(f"{source}: top level must be an object")
    tpl_id = raw.get("id")
    if not isinstance(tpl_id, str) or not _SLUG_RE.match(tpl_id):
        raise TemplateError(f"{source}: id must be a slug")
    if raw.get("category") not in CATEGORIES:
        raise TemplateError(f"{source}: category must be one of {CATEGORIES}")
    if raw.get("pad_type") not in PAD_TYPES:
        raise TemplateError(f"{source}: pad_type must be one of {PAD_TYPES}")
    for field in ("title", "description"):
        if not _localized(raw.get(field), "fr") or not _localized(raw.get(field), "en"):
            raise TemplateError(f"{source}: {field} needs at least fr and en")
    if not isinstance(raw.get("data"), dict) or not raw["data"]:
        raise TemplateError(f"{source}: data must be a non-empty object")
    tags = raw.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise TemplateError(f"{source}: tags must be a list of strings")
    cards = raw.get("flashcards", [])
    if not isinstance(cards, list) or not all(
        isinstance(c, dict)
        and isinstance(c.get("question"), str) and c["question"].strip()
        and isinstance(c.get("answer"), str) and c["answer"].strip()
        for c in cards
    ):
        raise TemplateError(f"{source}: flashcards need question/answer pairs")
    data_i18n = raw.get("data_i18n", {})
    if not isinstance(data_i18n, dict) or not all(
        locale in LOCALES
        and isinstance(variant, dict)
        and variant
        for locale, variant in data_i18n.items()
    ):
        raise TemplateError(
            f"{source}: data_i18n must map locales to non-empty objects"
        )
    cards_i18n = raw.get("flashcards_i18n", {})
    if not isinstance(cards_i18n, dict) or not all(
        locale in LOCALES
        and isinstance(variant, list)
        and len(variant) == len(cards)
        and all(
            isinstance(c, dict)
            and isinstance(c.get("question"), str) and c["question"].strip()
            and isinstance(c.get("answer"), str) and c["answer"].strip()
            for c in variant
        )
        for locale, variant in cards_i18n.items()
    ):
        raise TemplateError(
            f"{source}: flashcards_i18n must map locales to "
            "question/answer lists matching flashcards"
        )
    return raw


@lru_cache(maxsize=1)
def load_templates() -> tuple[dict, ...]:
    """All shipped templates, sorted by category then id.

    A broken community file is logged and skipped rather than taking the
    whole gallery down; CI tests validate every file strictly.
    """
    templates: list[dict] = []
    seen: set[str] = set()
    for path in sorted(TEMPLATES_DIR.glob("*.json")):
        try:
            tpl = validate_template(
                json.loads(path.read_text(encoding="utf-8")), path.name
            )
        except (OSError, json.JSONDecodeError, TemplateError) as exc:
            logger.warning("template gallery: skipping %s (%s)", path.name, exc)
            continue
        if tpl["id"] in seen:
            logger.warning("template gallery: duplicate id %s skipped", tpl["id"])
            continue
        seen.add(tpl["id"])
        templates.append(tpl)
    return tuple(sorted(templates, key=lambda t: (t["category"], t["id"])))


def get_template(template_id: str) -> Optional[dict]:
    for tpl in load_templates():
        if tpl["id"] == template_id:
            return tpl
    return None


def localized_data(tpl: dict, locale: str = "fr") -> dict:
    """Pad content in ``locale`` (``data_i18n`` variant, else French)."""
    variants = tpl.get("data_i18n") or {}
    variant = variants.get(locale) or variants.get(locale.split("-")[0])
    if isinstance(variant, dict) and variant:
        return variant
    return tpl.get("data") or {}


def localized_flashcards(tpl: dict, locale: str = "fr") -> list[dict]:
    """Flashcards in ``locale`` (``flashcards_i18n``, else French)."""
    variants = tpl.get("flashcards_i18n") or {}
    variant = variants.get(locale) or variants.get(locale.split("-")[0])
    if isinstance(variant, list) and variant:
        return variant
    return tpl.get("flashcards", [])


def preview_lines(tpl: dict, locale: str = "fr", limit: int = 5) -> list[str]:
    """Real-content miniature lines for the gallery card (anti-slop:
    show what is actually inside, not a decorative tile), in the
    same locale the clone would materialise."""
    data = localized_data(tpl, locale)
    lines: list[str] = []
    pad_type = tpl.get("pad_type")
    if pad_type == "document":
        for raw in str(data.get("content", "")).splitlines():
            text = re.sub(r"^#{1,6}\s*", "", raw).strip()
            text = re.sub(r"^>\s?", "", text).strip()
            text = re.sub(r"^[-*]\s*(\[[ x]\]\s*)?", "– ", text).strip()
            text = text.replace("**", "").replace("`", "")
            if len(text) > 2 and not re.fullmatch(r"[-:| ]+", text):
                lines.append(text)
    elif pad_type == "kanban":
        for col in data.get("columns", []):
            cards = [c.get("title", "") for c in col.get("cards", [])]
            lines.append(f"{col.get('title', '')} ({len(cards)})")
            lines.extend(f"– {title}" for title in cards[:2] if title)
    elif pad_type == "gantt":
        lines.extend(
            str(t.get("name", "")) for t in data.get("tasks", []) if t.get("name")
        )
    elif pad_type == "database":
        cols = [c.get("name", "") for c in data.get("columns", [])]
        if cols:
            lines.append(" · ".join(cols))
        col_ids = [c.get("id") for c in data.get("columns", [])]
        for row in data.get("rows", [])[:3]:
            cells = row.get("cells", {})
            values = [str(cells.get(cid, "")).strip() for cid in col_ids]
            joined = " · ".join(v for v in values if v)
            if joined:
                lines.append(joined)
    elif pad_type == "latex":
        lines.extend(
            line.strip() for line in str(data.get("source", "")).splitlines()
            if line.strip() and not line.strip().startswith("%")
        )
    elif pad_type == "canvas":
        lines.extend(
            str(e.get("text", "")).strip()
            for e in data.get("elements", [])
            if isinstance(e, dict) and e.get("type") == "text" and e.get("text")
        )
    for card in localized_flashcards(tpl, locale)[:2]:
        lines.append(f"? {card['question']}")
    return [line[:90] for line in lines if line.strip()][:limit]


def public_template(tpl: dict, locale: str = "fr") -> dict:
    """Gallery listing shape: metadata + preview, never the full data."""
    return {
        "id": tpl["id"],
        "category": tpl["category"],
        "pad_type": tpl["pad_type"],
        "title": _localized(tpl.get("title"), locale),
        "description": _localized(tpl.get("description"), locale),
        "tags": list(tpl.get("tags", [])),
        "preview": preview_lines(tpl, locale),
        "flashcard_count": len(tpl.get("flashcards", [])),
    }


def _substitute_dates(value: Any, today: date) -> Any:
    if isinstance(value, str):
        def repl(match: re.Match) -> str:
            sign, days = match.group(1), match.group(2)
            offset = int(days) if days else 0
            if sign == "-":
                offset = -offset
            return (today + timedelta(days=offset)).isoformat()
        return _DATE_PLACEHOLDER_RE.sub(repl, value)
    if isinstance(value, list):
        return [_substitute_dates(v, today) for v in value]
    if isinstance(value, dict):
        return {k: _substitute_dates(v, today) for k, v in value.items()}
    return value


def _collect_ids(value: Any, found: set[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "id" and isinstance(item, str) and item:
                found.add(item)
            else:
                _collect_ids(item, found)
    elif isinstance(value, list):
        for item in value:
            _collect_ids(item, found)


def _remap_ids(value: Any, mapping: dict[str, str]) -> Any:
    if isinstance(value, str):
        return mapping.get(value, value)
    if isinstance(value, list):
        return [_remap_ids(v, mapping) for v in value]
    if isinstance(value, dict):
        return {
            mapping.get(k, k): _remap_ids(v, mapping) for k, v in value.items()
        }
    return value


def materialize(
    tpl: dict, locale: str = "fr", today: Optional[date] = None
) -> dict:
    """A fresh, fully independent copy of the template's pad content.

    Deep copy of the ``locale`` variant (French fallback) + date
    substitution + id regeneration. Mutating the result can never
    affect the template or another clone.
    """
    today = today or date.today()
    data = _substitute_dates(copy.deepcopy(localized_data(tpl, locale)), today)
    ids: set[str] = set()
    _collect_ids(data, ids)
    mapping = {old: f"{old}-{uuid.uuid4().hex[:8]}" for old in ids}
    return _remap_ids(data, mapping)
