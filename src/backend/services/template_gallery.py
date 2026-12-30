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

Cloning deep-copies the data, regenerates every internal ``id`` (and
references to it: dependencies, groupBy, database cell keys, field ids)
*before* substituting any placeholder, then substitutes ``{{...}}``
placeholders in every string, single pass (issue #469):

- built-ins, always available: ``{{date}}``/``{{today}}`` (ISO day of the
  clone), ``{{today+14d}}``/``{{today-7d}}`` (ISO day offset from clone
  day), ``{{heure}}``/``{{time}}`` (``HH:MM`` time of the clone),
  ``{{titre}}``/``{{title}}`` (the created pad's title). A variable
  supplied by the caller can never override a built-in. Date and time
  are read in the *user's* timezone (the browser sends its IANA name,
  e.g. ``Europe/Paris``; see ``resolve_timezone`` for the fallback when
  it sends none) — never the server/container clock, which runs in UTC
  in production and stamped 05:21 on a pad cloned at 06:21 Paris (#469).
- named variables, declared optionally in the template's ``variables``
  list (name/label/required/default/placeholder, see
  ``templates_data/README.md``) or simply used in the content without
  being declared (then exposed with ``label = name``, not required).
  Resolution order: caller-supplied value, else the declared default,
  else the placeholder is left as literal text.
- ``{{ nom }}`` (surrounding spaces) is equivalent to ``{{nom}}``.

Every substituted value (and the pad title) is HTML-escaped first, so a
variable value can never inject markup into the stored pad content. A
value that is itself e.g. the literal text ``{{date}}`` is never
rescanned: substitution is one pass over the original template text.
Nothing is written back to the template files.
"""

from __future__ import annotations

import copy
import html
import json
import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone, tzinfo
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates_data"

CATEGORIES = ("project", "study", "research", "productivity", "personal")
PAD_TYPES = ("canvas", "document", "kanban", "gantt", "latex", "database")
LOCALES = ("fr", "en", "de", "es", "zh-CN")

# Built-in placeholder names (and their aliases); a declared or supplied
# variable can never use one of these names (validate_template rejects
# it, and materialize ignores a supplied value for one).
BUILTIN_VARIABLE_NAMES = frozenset({"date", "today", "heure", "time", "titre", "title"})

# Fallback timezone for {{date}}/{{heure}} when the caller sends none
# (API/MCP/older clients) or sends an unknown name. Alcove stores no
# per-user profile timezone, so the browser's IANA name is the only
# user-local source; when it is absent the choice is between the
# container clock (UTC in production — the #469 bug) and the product's
# home timezone. Europe/Paris matches the default locale (fr) and the
# shipped templates' reference content, so it wins over UTC. A wrong
# fallback only ever stamps a pad a few hours off; it never blocks a
# clone, which is why an invalid name falls back instead of erroring.
DEFAULT_TIMEZONE_NAME = "Europe/Paris"

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
# A variable name: a letter (accented letters allowed) then letters,
# digits, underscore or hyphen.
VARIABLE_NAME_RE = re.compile(r"^[^\W\d_][\w-]*$", re.UNICODE)
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_DATE_OFFSET_RE = re.compile(r"^today([+-])(\d{1,4})d$")


class TemplateError(ValueError):
    """A template data file does not match the documented schema."""


def resolve_timezone(name: Optional[str] = None) -> tzinfo:
    """The tzinfo ``{{date}}``/``{{heure}}`` are read in.

    ``name`` is the caller's IANA timezone (the browser's
    ``Intl.DateTimeFormat().resolvedOptions().timeZone``). Missing,
    blank or unknown names fall back to ``DEFAULT_TIMEZONE_NAME``;
    if even that cannot load (no tzdata on the host — the pinned
    ``tzdata`` wheel in requirements.lock normally prevents this),
    UTC is the last resort rather than crashing a clone.
    """
    for candidate in (name, DEFAULT_TIMEZONE_NAME):
        cleaned = (candidate or "").strip()
        if not cleaned:
            continue
        try:
            return ZoneInfo(cleaned)
        except (ZoneInfoNotFoundError, ValueError):
            continue
    return timezone.utc


def _local_now(
    timezone_name: Optional[str] = None,
    now: Optional[datetime] = None,
) -> datetime:
    """``now`` expressed in the user's timezone (default: this instant).

    An aware ``now`` is converted; a naive one is taken as wall time
    already in the user's timezone (the shape tests and older callers
    pass), so its ``HH:MM``/day survive unchanged.
    """
    tz = resolve_timezone(timezone_name)
    if now is None:
        return datetime.now(tz)
    if now.tzinfo is None:
        return now.replace(tzinfo=tz)
    return now.astimezone(tz)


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
    _validate_variables(raw.get("variables", []), source)
    return raw


def _is_localized_label(value: Any) -> bool:
    """A declared-variable label: a plain string, or a locale dict with
    at least fr+en (same rule as template title/description)."""
    if isinstance(value, str) and value.strip():
        return True
    return (
        isinstance(value, dict)
        and bool(_localized(value, "fr"))
        and bool(_localized(value, "en"))
    )


def _is_localized_opt(value: Any) -> bool:
    """A declared-variable default/placeholder: a string, or a locale
    dict of strings; empty values are fine (e.g. an empty default)."""
    if isinstance(value, str):
        return True
    return isinstance(value, dict) and all(isinstance(v, str) for v in value.values())


def _validate_variables(variables: Any, source: str) -> None:
    if not isinstance(variables, list):
        raise TemplateError(f"{source}: variables must be a list")
    seen: set[str] = set()
    for i, decl in enumerate(variables):
        if not isinstance(decl, dict):
            raise TemplateError(f"{source}: variables[{i}] must be an object")
        name = decl.get("name")
        if not isinstance(name, str) or not VARIABLE_NAME_RE.match(name):
            raise TemplateError(f"{source}: variables[{i}].name is not a valid name")
        if name in BUILTIN_VARIABLE_NAMES:
            raise TemplateError(
                f"{source}: variables[{i}].name '{name}' is a built-in, "
                "it cannot be declared"
            )
        if name in seen:
            raise TemplateError(f"{source}: duplicate variable name '{name}'")
        seen.add(name)
        if not _is_localized_label(decl.get("label")):
            raise TemplateError(
                f"{source}: variables[{i}].label must be a string or an "
                "object with at least fr and en"
            )
        if "required" in decl and not isinstance(decl["required"], bool):
            raise TemplateError(f"{source}: variables[{i}].required must be a bool")
        for field in ("default", "placeholder"):
            if field in decl and not _is_localized_opt(decl[field]):
                raise TemplateError(
                    f"{source}: variables[{i}].{field} must be a string or "
                    "a localized object"
                )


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


def localized_title(tpl: dict, locale: str = "fr") -> str:
    """The template's own title in ``locale`` — the default pad title
    when the caller does not supply one, and the ``{{titre}}`` value."""
    return _localized(tpl.get("title"), locale)


def _localized_opt(value: Any, locale: str) -> str:
    if isinstance(value, dict):
        return _localized(value, locale)
    return str(value or "")


def _scan_variable_names(value: Any, names: list[str], seen: set[str]) -> None:
    """Collect placeholder names used in ``value`` (recursively), in
    first-appearance order, skipping built-ins and date-offset forms."""
    if isinstance(value, str):
        for match in _PLACEHOLDER_RE.finditer(value):
            inner = match.group(1)
            if inner in BUILTIN_VARIABLE_NAMES or _DATE_OFFSET_RE.match(inner):
                continue
            if not VARIABLE_NAME_RE.match(inner):
                continue
            if inner not in seen:
                seen.add(inner)
                names.append(inner)
    elif isinstance(value, list):
        for item in value:
            _scan_variable_names(item, names, seen)
    elif isinstance(value, dict):
        for item in value.values():
            _scan_variable_names(item, names, seen)


def discover_variable_names(tpl: dict, locale: str = "fr") -> list[str]:
    """Variable names used in the template's localized content that are
    not already declared in ``variables`` — exposed with ``label = name``."""
    declared = {d["name"] for d in tpl.get("variables", []) or []}
    names: list[str] = []
    seen = set(declared)
    _scan_variable_names(localized_data(tpl, locale), names, seen)
    for card in localized_flashcards(tpl, locale):
        _scan_variable_names(card.get("question", ""), names, seen)
        _scan_variable_names(card.get("answer", ""), names, seen)
    return names


def public_variables(tpl: dict, locale: str = "fr") -> list[dict]:
    """Declared variables (localized) followed by undeclared ones found
    in the content, in order of appearance. Built-ins are never listed."""
    out = []
    for decl in tpl.get("variables", []) or []:
        out.append({
            "name": decl["name"],
            "label": _localized_opt(decl.get("label"), locale) or decl["name"],
            "required": bool(decl.get("required", False)),
            "default": _localized_opt(decl.get("default"), locale),
            "placeholder": _localized_opt(decl.get("placeholder"), locale),
        })
    for name in discover_variable_names(tpl, locale):
        out.append({
            "name": name, "label": name, "required": False,
            "default": "", "placeholder": "",
        })
    return out


def preview_lines(
    tpl: dict,
    locale: str = "fr",
    limit: int = 5,
    timezone_name: Optional[str] = None,
    now: Optional[datetime] = None,
) -> list[str]:
    """Real-content miniature lines for the gallery card (anti-slop:
    show what is actually inside, not a decorative tile), in the
    same locale the clone would materialise, with placeholders resolved
    to representative preview text instead of raw ``{{...}}``."""
    preview_values = _preview_substitution_values(
        tpl, locale, timezone_name=timezone_name, now=now
    )
    data = substitute_template_variables(
        copy.deepcopy(localized_data(tpl, locale)), preview_values
    )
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
        question = substitute_template_variables(card["question"], preview_values)
        lines.append(f"? {question}")
    return [line[:90] for line in lines if line.strip()][:limit]


def _preview_substitution_values(
    tpl: dict,
    locale: str,
    timezone_name: Optional[str] = None,
    now: Optional[datetime] = None,
) -> dict[str, str]:
    """Placeholder values for the gallery preview: real-looking built-ins,
    and for named variables the default or ``[Label]`` — never a raw
    ``{{...}}`` placeholder shown to the user browsing the gallery.
    Built-ins use the same user-local clock as the clone itself, so the
    preview never promises a different date/time than the pad gets."""
    local_now = _local_now(timezone_name, now)
    today_iso = local_now.date().isoformat()
    now_str = local_now.strftime("%H:%M")
    title = localized_title(tpl, locale)
    values: dict[str, str] = {
        "date": today_iso, "today": today_iso,
        "heure": now_str, "time": now_str,
        "titre": title, "title": title,
    }
    for decl in tpl.get("variables", []) or []:
        default = _localized_opt(decl.get("default"), locale)
        if default:
            values[decl["name"]] = default
        else:
            label = _localized_opt(decl.get("label"), locale) or decl["name"]
            values[decl["name"]] = f"[{label}]"
    # Undeclared variables discovered in the content get the same
    # treatment, so the preview never shows a raw placeholder.
    for name in discover_variable_names(tpl, locale):
        values.setdefault(name, f"[{name}]")
    return values


def public_template(
    tpl: dict,
    locale: str = "fr",
    timezone_name: Optional[str] = None,
    now: Optional[datetime] = None,
) -> dict:
    """Gallery listing shape: metadata + preview, never the full data."""
    return {
        "id": tpl["id"],
        "category": tpl["category"],
        "pad_type": tpl["pad_type"],
        "title": _localized(tpl.get("title"), locale),
        "description": _localized(tpl.get("description"), locale),
        "tags": list(tpl.get("tags", [])),
        "preview": preview_lines(
            tpl, locale, timezone_name=timezone_name, now=now
        ),
        "flashcard_count": len(tpl.get("flashcards", [])),
        "variables": public_variables(tpl, locale),
    }


def substitute_template_variables(value: Any, values: dict[str, str]) -> Any:
    """Replace every ``{{name}}`` placeholder in ``value`` (recursively,
    strings/lists/dicts) with ``values[name]``, a single pass over the
    original text: a substituted value is never itself rescanned, and a
    placeholder with no entry in ``values`` is left exactly as written.
    ``{{today+Nd}}`` / ``{{today-Nd}}`` are computed from ``values["date"]``."""
    if isinstance(value, str):
        def repl(match: re.Match) -> str:
            inner = match.group(1)
            offset = _DATE_OFFSET_RE.match(inner)
            if offset and "date" in values:
                sign, days = offset.group(1), offset.group(2)
                delta = int(days)
                if sign == "-":
                    delta = -delta
                base = date.fromisoformat(values["date"])
                return (base + timedelta(days=delta)).isoformat()
            if inner in values:
                return values[inner]
            return match.group(0)
        return _PLACEHOLDER_RE.sub(repl, value)
    if isinstance(value, list):
        return [substitute_template_variables(v, values) for v in value]
    if isinstance(value, dict):
        return {k: substitute_template_variables(v, values) for k, v in value.items()}
    return value


def resolve_substitution_values(
    tpl: dict,
    locale: str = "fr",
    *,
    today: Optional[date] = None,
    now: Optional[datetime] = None,
    title: Optional[str] = None,
    variables: Optional[dict[str, str]] = None,
    timezone_name: Optional[str] = None,
) -> dict[str, str]:
    """The ``name -> escaped value`` map a clone substitutes with.

    Caller-supplied values and the resolved title are HTML-escaped so a
    variable can never inject markup into the stored pad content;
    declared defaults are shipped template content and are not (same
    trust level as the rest of ``data``). Built-ins are resolved last,
    so a supplied value can never override one (e.g. ``{"date": "x"}``
    is ignored for ``{{date}}``).

    ``{{date}}``/``{{today}}``/``{{today±Nd}}`` and ``{{heure}}``/
    ``{{time}}`` all derive from one instant read in the user's
    timezone (``timezone_name``, else the Europe/Paris fallback), so
    a clone near midnight never mixes yesterday's date with today's
    time. An explicit ``today`` still wins over the derived day.
    """
    local_now = _local_now(timezone_name, now)
    today = today or local_now.date()
    now = local_now
    resolved_title = (title or "").strip() or localized_title(tpl, locale)

    values: dict[str, str] = {}
    for decl in tpl.get("variables", []) or []:
        default = _localized_opt(decl.get("default"), locale)
        if default:
            # Shipped template content, same trust level as the rest of
            # `data` — not escaped, so e.g. an apostrophe in a default
            # ("Aujourd'hui") is not turned into an HTML entity.
            values[decl["name"]] = default
    for name, value in (variables or {}).items():
        if name in BUILTIN_VARIABLE_NAMES or not VARIABLE_NAME_RE.match(name):
            continue
        if value:
            values[name] = html.escape(str(value), quote=True)

    today_iso = today.isoformat()
    title_html = html.escape(resolved_title, quote=True)
    values.update({
        "date": today_iso, "today": today_iso,
        "heure": now.strftime("%H:%M"), "time": now.strftime("%H:%M"),
        "titre": title_html, "title": title_html,
    })
    return values


def find_unresolved_variables(value: Any) -> list[str]:
    """Names still present as a literal ``{{name}}`` placeholder in
    materialized ``value`` (data or flashcard text) — i.e. no value and
    no default were available for them. Built-ins and date-offset forms
    are always resolved, so they never appear here."""
    found: set[str] = set()

    def scan(v: Any) -> None:
        if isinstance(v, str):
            for match in _PLACEHOLDER_RE.finditer(v):
                inner = match.group(1)
                if inner in BUILTIN_VARIABLE_NAMES or _DATE_OFFSET_RE.match(inner):
                    continue
                if VARIABLE_NAME_RE.match(inner):
                    found.add(inner)
        elif isinstance(v, list):
            for item in v:
                scan(item)
        elif isinstance(v, dict):
            for item in v.values():
                scan(item)

    scan(value)
    return sorted(found)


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
    tpl: dict,
    locale: str = "fr",
    today: Optional[date] = None,
    variables: Optional[dict[str, str]] = None,
    title: Optional[str] = None,
    now: Optional[datetime] = None,
    timezone_name: Optional[str] = None,
) -> dict:
    """A fresh, fully independent copy of the template's pad content.

    Deep copy of the ``locale`` variant (French fallback), id
    regeneration, *then* placeholder substitution (built-ins + named
    ``variables``) — in that order, so a supplied variable value that
    happens to equal one of the template's own internal ids is never
    swept up by the id remap, which only ever sees the original,
    unsubstituted template ids. Mutating the result can never affect
    the template or another clone.
    """
    data = copy.deepcopy(localized_data(tpl, locale))
    ids: set[str] = set()
    _collect_ids(data, ids)
    mapping = {old: f"{old}-{uuid.uuid4().hex[:8]}" for old in ids}
    data = _remap_ids(data, mapping)
    values = resolve_substitution_values(
        tpl, locale, today=today, now=now, title=title,
        variables=variables, timezone_name=timezone_name,
    )
    return substitute_template_variables(data, values)
