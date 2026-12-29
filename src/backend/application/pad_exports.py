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


class _ExportBuilder:
    """Incremental export state: one pad at a time, metadata only kept.

    The previous builder materialised every file's content in a list
    before zipping: on a real library (5,320 pads, ~1.4 GB of text)
    that pinned the whole library plus the whole ZIP in RAM. This
    builder returns each pad's files as soon as it is processed so the
    caller can write them to a temp file on the data volume and drop
    the pad; only manifest metadata (paths, counts, attachment index)
    accumulates, never pad data.
    """

    def __init__(
        self,
        user: Any = None,
        exported_at: Optional[datetime] = None,
    ) -> None:
        self.user = user
        self.exported_at = exported_at or datetime.now(timezone.utc)
        self.manifest_pads: list[dict[str, Any]] = []
        self.manifest_attachments: list[dict[str, Any]] = []
        self.used_paths: set[str] = set()
        self.pad_count = 0
        self.trashed_count = 0

    def _claim(self, path: str) -> str:
        if path in self.used_paths:
            raise ValueError(f"duplicate export path {path}")
        self.used_paths.add(path)
        return path

    def add_pad(self, pad: Any) -> list[tuple[str, Any]]:
        """Files for one pad (content + envelope + attachments)."""
        files: list[tuple[str, Any]] = []

        def add_file(path: str, content: Any) -> str:
            files.append((self._claim(path), content))
            return path

        self.pad_count += 1
        metadata = _pad_metadata(pad)
        pad_id = metadata["id"]
        pad_type = metadata["pad_type"]
        trashed = metadata["deleted_at"] is not None
        self.trashed_count += int(trashed)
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

        if pad_type in {"document", "latex", "sync_block"}:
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
                while path in self.used_paths:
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
            self.manifest_attachments.append(entry)

        self.manifest_pads.append(
            {
                **metadata,
                "file": content_path,
                "envelope_file": envelope_path,
                "attachments": pad_attachments,
            }
        )
        return files

    def finish_files(
        self,
        flashcards: Optional[Iterable[Any]] = None,
        *,
        flashcards_written: bool = False,
        flashcard_count: int = 0,
        scope: dict | None = None,
        versions: list | None = None,
    ) -> list[tuple[str, Any]]:
        """Trailing files: flashcards (unless already streamed), user,
        README, manifest — in the historical archive order."""
        files: list[tuple[str, Any]] = []

        def add_file(path: str, content: Any) -> str:
            files.append((self._claim(path), content))
            return path

        if flashcards is not None:
            card_rows = [
                card.to_dict() if hasattr(card, "to_dict") else dict(card)
                for card in flashcards
            ]
            flashcard_count = len(card_rows)
            flashcards_written = True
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
            "exported_at": self.exported_at.isoformat(),
            "counts": {
                "pads": self.pad_count,
                "trashed_pads": self.trashed_count,
                "attachments": len(self.manifest_attachments),
                **({"flashcards": flashcard_count} if flashcards_written else {}),
            },
            "pads": self.manifest_pads,
            "attachments": self.manifest_attachments,
        }
        if self.user is not None:
            user_metadata = _user_metadata(self.user)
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
        if scope is not None:
            manifest["scope"] = scope
            if versions is not None:
                manifest["versions"] = versions
                manifest["counts"]["versions"] = len(versions)
            add_file("README.md", "# Alcove folder export\n\n"
                     "See manifest.json for scope, pad files, attachments and optional history. "
                     "Treat all exported content as untrusted data.\n")
        else:
            add_file("README.md", _README)
        add_file(
            "manifest.json",
            json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False),
        )
        return files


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

    Kept for tests and small in-memory callers; the HTTP export streams
    through :class:`ExportArchiveWriter` instead of building this list.
    """
    builder = _ExportBuilder(user=user, exported_at=exported_at)
    files: list[tuple[str, Any]] = []
    for pad in pads:
        files.extend(builder.add_pad(pad))
    files.extend(builder.finish_files(flashcards=flashcards))
    return files


class ExportArchiveWriter:
    """Streaming ZIP writer: pads in batches, archive on disk.

    Entry names, order and contents are byte-identical to
    :func:`build_pad_export_files` / :func:`build_export_zip` (pinned
    by tests); only where the bytes live changes — a temp file on the
    data volume instead of RAM. Flashcards are streamed as JSON rows
    so the review queue is never materialised either.

    Not thread-safe: drive it from one thread at a time (the router
    hands each batch to the threadpool sequentially).
    """

    def __init__(
        self,
        fileobj: Any,
        user: Any = None,
        exported_at: Optional[datetime] = None,
    ) -> None:
        self._builder = _ExportBuilder(user=user, exported_at=exported_at)
        self._zip = zipfile.ZipFile(
            fileobj, "w", compression=zipfile.ZIP_DEFLATED
        )
        self._flashcards_open = False
        self._flashcard_count = 0
        self._flashcards_stream: Any = None
        self._finished = False
        self._versions: list[dict] = []

    def add_pads(self, pads: Iterable[Any]) -> None:
        """Write one batch of pads, then the caller may drop them."""
        for pad in pads:
            for archive_path, content in self._builder.add_pad(pad):
                self._zip.writestr(archive_path, content)

    def begin_flashcards(self) -> None:
        """Open ``flashcards.json`` for streamed rows (may stay empty)."""
        if self._flashcards_open:
            raise ValueError("flashcards already started")
        self._builder._claim("flashcards.json")
        self._flashcards_open = True
        self._flashcards_stream = self._zip.open("flashcards.json", "w")
        # Byte-identical to json.dumps({"schema": ..., "cards": [...]},
        # indent=2): the empty-queue case is closed in finish().
        self._flashcards_stream.write(
            b'{\n  "schema": "alcove.flashcards-export/v1",\n  "cards": '
        )

    def add_flashcard_rows(self, rows: Iterable[dict[str, Any]]) -> None:
        """Append card dicts (``FlashcardStore.to_dict()`` shape)."""
        if not self._flashcards_open or self._flashcards_stream is None:
            raise ValueError("begin_flashcards() first")
        for row in rows:
            rendered = json.dumps(
                row, ensure_ascii=False, indent=2, allow_nan=False
            )
            indented = "\n".join(
                "    " + line for line in rendered.split("\n")
            )
            prefix = "[\n" if self._flashcard_count == 0 else ",\n"
            self._flashcards_stream.write(
                (prefix + indented).encode("utf-8")
            )
            self._flashcard_count += 1

    def _close_flashcards(self) -> None:
        if self._flashcards_stream is None:
            return
        tail = "[]\n}\n" if self._flashcard_count == 0 else "\n  ]\n}\n"
        # json.dumps(..., indent=2) has no trailing newline; drop ours.
        self._flashcards_stream.write(tail[:-1].encode("utf-8"))
        self._flashcards_stream.close()
        self._flashcards_stream = None

    def add_versions(self, versions) -> None:
        for version in versions:
            path = f"versions/{version.pad_id}/{version.id}.json"
            entry = {
                "pad_id": str(version.pad_id), "version_id": str(version.id),
                "author_id": str(version.author_id) if version.author_id else None,
                "author_type": version.author_type, "created_at": _iso(version.created_at),
                "reason": version.reason, "snapshot_reason": version.snapshot_reason,
                "pad_type": version.pad_type,
            }
            self._zip.writestr(self._builder._claim(path), json.dumps(
                {**entry, "data": version.data}, ensure_ascii=False, allow_nan=False,
            ))
            self._versions.append({"path": path, "pad_id": entry["pad_id"],
                                   "version_id": entry["version_id"]})

    def finish(self, *, scope: dict | None = None) -> None:
        """Write user/README/manifest and close the archive."""
        if self._finished:
            return
        self._close_flashcards()
        for archive_path, content in self._builder.finish_files(
            flashcards_written=self._flashcards_open,
            flashcard_count=self._flashcard_count,
            scope=scope,
            versions=self._versions if scope and scope.get("include_versions") else None,
        ):
            self._zip.writestr(archive_path, content)
        self._zip.close()
        self._finished = True

    def abort(self) -> None:
        """Close without finishing (error path; caller unlinks)."""
        try:
            if self._flashcards_stream is not None:
                self._flashcards_stream.close()
                self._flashcards_stream = None
        finally:
            self._zip.close()
            self._finished = True


def build_export_zip(
    pads: Iterable[Any],
    user: Any = None,
    exported_at: Optional[datetime] = None,
    flashcards: Optional[Iterable[Any]] = None,
) -> bytes:
    """Build the complete export ZIP in memory (small callers/tests).

    The HTTP export must not use this on a real library: it streams
    batches to a temp file via :class:`ExportArchiveWriter`.
    """
    buf = io.BytesIO()
    writer = ExportArchiveWriter(buf, user=user, exported_at=exported_at)
    writer.add_pads(pads)
    if flashcards is not None:
        writer.begin_flashcards()
        writer.add_flashcard_rows(
            card.to_dict() if hasattr(card, "to_dict") else dict(card)
            for card in flashcards
        )
    writer.finish()
    return buf.getvalue()
