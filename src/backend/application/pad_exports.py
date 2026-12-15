"""Pure helpers for the complete, lossless user export archive.

The archive is the owner's exit door: every pad they own (trash included
unless the caller filters it out) in a human-editable form *and* as a
lossless JSON envelope, embedded attachments extracted to real files, a
versioned manifest, and the owner's profile/settings. Secrets are never
included: no API tokens, no MCP keys, no sharing whitelist (other users'
identifiers), no roles.
"""

import base64
import binascii
import hashlib
import io
import json
import re
import zipfile
from datetime import datetime, timezone
from typing import Any, Iterable, Optional
from urllib.parse import unquote_to_bytes

EXPORT_SCHEMA = "alcove.export/v2"
PAD_ENVELOPE_SCHEMA = "alcove.pad-export/v1"

_README = """# Alcove export

This archive contains everything you own in Alcove, in open formats.

- `manifest.json` — versioned index of the whole export
  (`alcove.export/v2`): export date, counts, and per-pad metadata with the
  archive path of each file.
- `user.json` — your profile, folders and workspace settings.
  No tokens, keys or other secrets are ever exported.
- One folder per library folder. Each pad appears as:
  - a human-editable file (`.md`, `.tex`, `.excalidraw`, or `.json` for
    structured pads such as kanban/gantt/database), and
  - a lossless `<name>--<id>.pad.json` envelope (structured pads carry the
    same envelope as their main `.json` file) holding the full metadata
    and the original pad data, suitable for re-import.
- `trash/` — pads currently in your trash, with `deleted_at` in their
  metadata, unless the export was requested without them.
- `flashcards.json` — your FSRS review queue: question, answer, source\n  pad provenance and scheduling state for every card.\n- `attachments/<pad-id>/` — files that were embedded in pad data as
  `data:` URIs, extracted back to real files. Attachments hosted at an
  external URL are listed in the manifest instead of being fetched.
"""


def _safe_segment(value: str) -> str:
    """Make one archive path segment safe while keeping names readable."""
    cleaned = re.sub(r"[^\w.-]+", "_", value, flags=re.UNICODE).strip("._")
    return cleaned if cleaned and cleaned not in {".", ".."} else "untitled"


def _iso(value: Any) -> Optional[str]:
    return value.isoformat() if value is not None else None


def _pad_metadata(pad: Any) -> dict[str, Any]:
    """Full owner-visible pad metadata, minus other users' identifiers."""
    return {
        "id": str(pad.id),
        "display_name": pad.display_name,
        "pad_type": getattr(pad, "pad_type", "canvas") or "canvas",
        "folder": getattr(pad, "folder", None),
        "tags": list(getattr(pad, "tags", None) or []),
        "theme": getattr(pad, "theme", None),
        "is_scratch": bool(getattr(pad, "is_scratch", False)),
        "sharing_policy": getattr(pad, "sharing_policy", "private"),
        "thumbnail_url": getattr(pad, "thumbnail_url", None),
        "source_url": getattr(pad, "source_url", None),
        "source_type": getattr(pad, "source_type", None),
        "source_author": getattr(pad, "source_author", None),
        "source_transform": getattr(pad, "source_transform", None),
        "ingested_at": _iso(getattr(pad, "ingested_at", None)),
        "created_at": _iso(getattr(pad, "created_at", None)),
        "updated_at": _iso(getattr(pad, "updated_at", None)),
        "deleted_at": _iso(getattr(pad, "deleted_at", None)),
    }


def _user_metadata(user: Any) -> dict[str, Any]:
    return {
        "id": str(user.id),
        "username": getattr(user, "username", None),
        "email": getattr(user, "email", None),
        "name": getattr(user, "name", None),
        "folders": getattr(user, "folders", None) or [],
        "open_pads": [str(pad_id) for pad_id in (getattr(user, "open_pads", None) or [])],
        "last_selected_pad": (
            str(user.last_selected_pad)
            if getattr(user, "last_selected_pad", None)
            else None
        ),
        "created_at": _iso(getattr(user, "created_at", None)),
        "updated_at": _iso(getattr(user, "updated_at", None)),
    }


def _find_attachments(data: Any) -> list[dict[str, str]]:
    """Collect {name, url} attachment dicts anywhere inside pad data."""
    found: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            name, url = node.get("name"), node.get("url")
            if isinstance(name, str) and isinstance(url, str) and url:
                key = (name, hashlib.sha256(url.encode()).hexdigest())
                if key not in seen:
                    seen.add(key)
                    found.append({"name": name, "url": url})
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    return found


def _decode_data_uri(url: str) -> Optional[bytes]:
    """Decode a data: URI, or return None if it is not a valid one."""
    match = re.match(r"data:([^;,]*)(;base64)?,(.*)", url, flags=re.DOTALL)
    if not match:
        return None
    payload = match.group(3)
    try:
        if match.group(2):
            return base64.b64decode(payload, validate=True)
        return unquote_to_bytes(payload)
    except (binascii.Error, ValueError):
        return None


def build_pad_export_files(
    pads: Iterable[Any],
    user: Any = None,
    exported_at: Optional[datetime] = None,
    flashcards: Optional[Iterable[Any]] = None,
) -> list[tuple[str, Any]]:
    """Return (archive path, str|bytes content) pairs for a full export.

    Documents and LaTeX stay directly editable, canvas files retain the
    Excalidraw JSON shape, structured pads use the versioned JSON envelope,
    and every pad also gets that envelope as a lossless sidecar so metadata
    and original data survive a round-trip. Trashed pads land under
    ``trash/``. Embedded ``data:`` attachments are extracted to
    ``attachments/<pad-id>/``; external attachment URLs are only listed in
    the manifest (the server never fetches them).
    """
    exported_at = exported_at or datetime.now(timezone.utc)
    files: list[tuple[str, Any]] = []
    manifest_pads: list[dict[str, Any]] = []
    manifest_attachments: list[dict[str, Any]] = []
    used_paths: set[str] = set()
    pad_count = 0
    trashed_count = 0

    def add_file(path: str, content: Any) -> str:
        if path in used_paths:
            raise ValueError(f"duplicate export path {path}")
        used_paths.add(path)
        files.append((path, content))
        return path

    for pad in pads:
        pad_count += 1
        metadata = _pad_metadata(pad)
        pad_id = metadata["id"]
        pad_type = metadata["pad_type"]
        trashed = metadata["deleted_at"] is not None
        trashed_count += int(trashed)
        name = _safe_segment(pad.display_name or "untitled")
        folder_parts = [
            _safe_segment(part)
            for part in re.split(r"[/\\]+", metadata["folder"] or "")
            if part and part not in {".", ".."}
        ]
        prefix = "/".join(
            [*(["trash"] if trashed else []), *folder_parts, f"{name}--{pad_id}"]
        )
        data = pad.data if pad.data is not None else {}
        format_name = data.get("format", "markdown") if isinstance(data, dict) else "markdown"
        envelope = {"schema": PAD_ENVELOPE_SCHEMA, "pad": metadata, "data": data}
        envelope_json = json.dumps(
            envelope, ensure_ascii=False, indent=2, allow_nan=False
        )

        if pad_type in {"document", "latex"}:
            is_latex = pad_type == "latex" or format_name == "latex"
            extension = ".tex" if is_latex else ".md"
            if isinstance(data, dict):
                # LaTeXPad stores its editor buffer under `source`; older
                # imported pads may still have the legacy `content` field.
                body = (
                    data.get("source", data.get("content", ""))
                    if pad_type == "latex"
                    else data.get("content", "")
                )
            else:
                body = data
            if not isinstance(body, str):
                body = json.dumps(body, ensure_ascii=False, indent=2)
            content_path = add_file(prefix + extension, body)
            envelope_path = add_file(prefix + ".pad.json", envelope_json)
        elif pad_type == "canvas":
            content_path = add_file(
                prefix + ".excalidraw",
                json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False),
            )
            envelope_path = add_file(prefix + ".pad.json", envelope_json)
        else:
            # Structured pads: the envelope is the main file, no sidecar.
            content_path = add_file(prefix + ".json", envelope_json)
            envelope_path = content_path

        pad_attachments: list[dict[str, Any]] = []
        for attachment in _find_attachments(data):
            entry: dict[str, Any] = {"pad_id": pad_id, "name": attachment["name"]}
            decoded = (
                _decode_data_uri(attachment["url"])
                if attachment["url"].startswith("data:")
                else None
            )
            if decoded is not None:
                base = _safe_segment(attachment["name"])
                path = f"attachments/{pad_id}/{base}"
                suffix = 2
                while path in used_paths:
                    stem, dot, ext = base.rpartition(".")
                    path = (
                        f"attachments/{pad_id}/{stem}-{suffix}.{ext}"
                        if dot and stem
                        else f"attachments/{pad_id}/{base}-{suffix}"
                    )
                    suffix += 1
                entry["file"] = add_file(path, decoded)
                entry["size_bytes"] = len(decoded)
            else:
                # External or undecodable: record where it lives, never fetch.
                entry["url"] = (
                    attachment["url"]
                    if not attachment["url"].startswith("data:")
                    else None
                )
            pad_attachments.append(entry)
            manifest_attachments.append(entry)

        manifest_pads.append(
            {
                **metadata,
                "file": content_path,
                "envelope_file": envelope_path,
                "attachments": pad_attachments,
            }
        )

    card_rows = [
        card.to_dict() if hasattr(card, "to_dict") else dict(card)
        for card in (flashcards or [])
    ]
    if flashcards is not None:
        add_file(
            "flashcards.json",
            json.dumps(
                {"schema": "alcove.flashcards-export/v1", "cards": card_rows},
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            ),
        )
    manifest: dict[str, Any] = {
        "schema": EXPORT_SCHEMA,
        "exported_at": exported_at.isoformat(),
        "counts": {
            "pads": pad_count,
            "trashed_pads": trashed_count,
            "attachments": len(manifest_attachments),
            **({"flashcards": len(card_rows)} if flashcards is not None else {}),
        },
        "pads": manifest_pads,
        "attachments": manifest_attachments,
    }
    if user is not None:
        user_metadata = _user_metadata(user)
        manifest["user"] = {
            "id": user_metadata["id"],
            "username": user_metadata["username"],
        }
        add_file(
            "user.json",
            json.dumps(
                {"schema": "alcove.user-export/v1", "user": user_metadata},
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            ),
        )
    add_file("README.md", _README)
    add_file(
        "manifest.json",
        json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False),
    )
    return files


def build_export_zip(
    pads: Iterable[Any],
    user: Any = None,
    exported_at: Optional[datetime] = None,
    flashcards: Optional[Iterable[Any]] = None,
) -> bytes:
    """Build the complete export ZIP in memory (call from a threadpool)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for archive_path, content in build_pad_export_files(
            pads, user=user, exported_at=exported_at, flashcards=flashcards
        ):
            zf.writestr(archive_path, content)
    return buf.getvalue()
