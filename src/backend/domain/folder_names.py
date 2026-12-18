"""Normalize persisted folder names at every read boundary.

Legacy pad.ws rows store folders as objects
``{"id": ..., "name": ..., "parent_id": ..., "sort_order": ...}``
while current Alcove code writes plain strings.  Returning the raw
JSONB list made the frontend sidebar crash on ``localeCompare``
(2026-12-18, real library): the wire contract is ``list[str]``, so
normalize here, once, instead of trusting stored shapes.
"""
from typing import Any, List


def _folder_name(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (int, float)):
        # A folder literally named "2026" may have been stored as a
        # JSON number by an import; keep it readable.
        return str(value).strip()
    if isinstance(value, dict):
        for key in ("name", "display_name", "title"):
            name = value.get(key)
            if isinstance(name, str) and name.strip():
                return name.strip()
    return ""


def normalize_folder_names(value: Any) -> List[str]:
    """Return deduped folder names from any legacy stored shape."""
    if not isinstance(value, (list, tuple)):
        return []
    names: List[str] = []
    seen = set()
    for item in value:
        name = _folder_name(item)
        if not name or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        names.append(name)
    return names
