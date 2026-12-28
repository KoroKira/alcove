"""
Single source of truth for serializing a pad to the JSON shape the frontend
consumes. Both the domain `Pad` object and raw `PadStore` SQL rows expose the
same attribute names, so one function covers every code path — which is exactly
what was missing when `theme` NULL got coerced to 'dark' in one path only.

Rules enforced here, once:
  - `theme` is passed through verbatim (None = follow the app-wide theme).
    NEVER coerce it to a default — that forces a theme override on every pad.
  - `pad_type` defaults to 'canvas', `tags` to [], `sharing_policy` to 'private'.
  - UUIDs and datetimes are stringified.
"""
from typing import Any, List, Literal, Optional, TYPE_CHECKING, overload
from typing_extensions import NotRequired, TypedDict

from domain.json_types import JsonValue

if TYPE_CHECKING:
    from domain.pad import PadDict


class SerializedPad(TypedDict):
    """Wire shape returned by ``serialize_pad``.

    ``data``/``whitelist``/``worker_id`` are only present when the
    matching opt-in flag (or a ``worker_id`` attribute) asks for
    them; with both flags on, the shape is ``domain.pad.PadDict``.
    """

    id: str
    owner_id: str
    display_name: str
    created_at: Optional[str]
    updated_at: Optional[str]
    sharing_policy: str
    theme: Optional[str]
    is_scratch: bool
    pad_type: str
    tags: List[str]
    folder: Optional[str]
    thumbnail_url: Optional[str]
    source_url: Optional[str]
    source_type: Optional[str]
    source_author: Optional[str]
    source_transform: Optional[str]
    ingested_at: Optional[str]
    created_via: Optional[str]
    # Dated verification (#465): derived status object, or None when
    # never verified. See application.pad_verification.
    verification: NotRequired[Optional[dict]]
    workspace_id: NotRequired[Optional[str]]
    data: NotRequired[Optional[JsonValue]]
    whitelist: NotRequired[List[str]]
    worker_id: NotRequired[Optional[str]]


def _verification(obj: Any) -> Optional[dict]:
    from application.pad_verification import verification_dict

    return verification_dict(obj)


def _iso(value: Any) -> Optional[str]:
    return value.isoformat() if value is not None else None


def _text(value: Any, fallback: str = "") -> str:
    """Wire contract is str: legacy rows/imports may hold null,
    numbers or {"name": ...} objects where text is declared, and
    the frontend sorts/searches these fields (localeCompare crash,
    2026-12-18). Degrade to a readable string, never crash."""
    if isinstance(value, str):
        return value
    if isinstance(value, bool) or value is None:
        return fallback
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        for key in ("name", "display_name", "title"):
            name = value.get(key)
            if isinstance(name, str) and name.strip():
                return name
    return fallback


def _text_list(value: Any) -> List[str]:
    if not isinstance(value, (list, tuple)):
        return []
    out: List[str] = []
    seen = set()
    for item in value:
        text = _text(item).strip()
        if text and text.casefold() not in seen:
            seen.add(text.casefold())
            out.append(text)
    return out


@overload
def serialize_pad(obj: Any, *, include_data: Literal[True],
                  include_whitelist: Literal[True],
                  worker_id: Any = None) -> "PadDict": ...


@overload
def serialize_pad(obj: Any, *, include_data: bool = False,
                  include_whitelist: bool = False,
                  worker_id: Any = None) -> SerializedPad: ...


def serialize_pad(obj: Any, *, include_data: bool = False,
                  include_whitelist: bool = False,
                  worker_id: Any = None) -> SerializedPad:
    """Serialize any pad-like object (domain Pad or PadStore row).

    Only the metadata fields are required on `obj`; `data`/`whitelist` are opt-in
    since raw list queries don't select them.
    """
    out: SerializedPad = {
        "id": str(obj.id),
        "owner_id": str(obj.owner_id),
        "display_name": _text(obj.display_name, "Sans titre"),
        "created_at": _iso(getattr(obj, "created_at", None)),
        "updated_at": _iso(getattr(obj, "updated_at", None)),
        "sharing_policy": getattr(obj, "sharing_policy", None) or "private",
        # Pass theme through as-is — None means "follow the app-wide theme".
        "theme": getattr(obj, "theme", None),
        "is_scratch": bool(getattr(obj, "is_scratch", False)),
        "pad_type": getattr(obj, "pad_type", None) or "canvas",
        "tags": _text_list(getattr(obj, "tags", None)),
        # None/empty = ungrouped.
        "folder": _text(getattr(obj, "folder", None)) or None,
        # None = fallback iconique par type dans le Dashboard ; sinon URL
        # de miniature (YouTube API, OG-image, cover PDF, snapshot canvas).
        "thumbnail_url": getattr(obj, "thumbnail_url", None) or None,
        # URL canonique de la source ingérée — pour la ligne "domaine +
        # favicon" persistante sur la carte, à la Recall.
        "source_url": getattr(obj, "source_url", None) or None,
        # Provenance (#121), passed through verbatim; None = unknown.
        "source_type": getattr(obj, "source_type", None) or None,
        "source_author": getattr(obj, "source_author", None) or None,
        "source_transform": getattr(obj, "source_transform", None) or None,
        "ingested_at": _iso(getattr(obj, "ingested_at", None)),
        # Creation channel (#255): "agent" | "session" | None (unknown).
        "created_via": getattr(obj, "created_via", None) or None,
        # Dated verification (#465), derived from the stored facts.
        # Local import: application.pad_verification imports PadStore,
        # which must not import this module at load time.
        "verification": _verification(obj),
        # #62 strict: the pad's single home workspace (None only on
        # pre-strict rows not yet repaired).
        "workspace_id": (str(obj.workspace_id) if getattr(obj, "workspace_id", None) else None),
    }
    if include_data:
        out["data"] = getattr(obj, "data", None)
    if include_whitelist:
        out["whitelist"] = [str(uid) for uid in (getattr(obj, "whitelist", None) or [])]
    # Full PadDict shape (data + whitelist) requires worker_id even when
    # it is None: omitting it makes FastAPI response validation fail with
    # a 500 (POST /api/pad/scratch, whose row has no worker_id attribute).
    if worker_id is not None or hasattr(obj, "worker_id") or (include_data and include_whitelist):
        wid = worker_id if worker_id is not None else getattr(obj, "worker_id", None)
        out["worker_id"] = wid if wid else None
    return out
