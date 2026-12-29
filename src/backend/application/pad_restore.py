"""Restore an Alcove export archive (issue #59, second half).

The export side (``application.pad_exports``, schema ``alcove.export/v2``)
is the owner's exit door; this module is the way back in. It only *parses
and validates* an uploaded archive into a :class:`RestorePlan` — the router
owns the database writes, so a dry-run preview and the real restore share
exactly the same validation and nothing is written before the whole archive
is known-good.

Restore is non-destructive by construction:

* every pad gets a fresh UUID and the importing user as owner — an archive
  can never overwrite, reassign or resurrect-by-id an existing pad, and
  restoring the same archive twice creates copies (reported, never silent);
* sharing is never restored: ``sharing_policy`` is forced to ``private``
  and the whitelist stays empty, because the export deliberately carries
  no other users' identifiers;
* folders merge as a union (nothing is removed from the importer's list);
* flashcards dedupe on the existing ``(owner, dedupe_key)`` rule.

Archive hardening: entry count / uncompressed-size caps (zip bombs),
path-traversal and duplicate-entry rejection, encrypted entries rejected,
manifest + envelope schema checked before any write. Attachments embedded
as ``data:`` URIs already live inside the envelope ``data`` verbatim, so the
extracted ``attachments/`` files need no separate handling; external
attachment URLs stay as-is in the data (never fetched).

Internal links (#505): a sync block is referenced from a host pad's
``data`` by stable id, as ``![[sync:<uuid>]]`` (``application.sync_blocks``).
Because every restored pad gets a fresh id, the router rewrites every such
reference through :func:`remap_sync_block_refs` before the pad is written,
using the full old-id -> new-id map built for this restore. A reference to
a source pad that is not part of the archive being restored is left
untouched (it already resolved to the ``unavailable`` tombstone before the
restore and still does after). Legacy ``[[title]]`` wikilinks need no such
remap: they resolve by title/folder, both preserved verbatim.
"""

from __future__ import annotations

import io
import json
import math
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from application.pad_exports import EXPORT_SCHEMA, PAD_ENVELOPE_SCHEMA

USER_EXPORT_SCHEMA = "alcove.user-export/v1"
FLASHCARDS_EXPORT_SCHEMA = "alcove.flashcards-export/v1"

# Pad types the app can render (application.pad_writes.VALID_PAD_TYPES plus
# the reserved dashboard type from domain.pad_schema). Anything else would
# restore as an unopenable pad, so it is a hard per-pad error.
KNOWN_PAD_TYPES = frozenset(
    {"canvas", "document", "kanban", "gantt", "latex", "database", "dashboard", "sync_block"}
)

# Caps. The upload itself is bounded at the router/middleware layer
# (RESTORE_MAX_BYTES, default 100 MiB); these bound what a small, highly
# compressible archive may expand into before we parse it.
MAX_ENTRIES = 20_000
MAX_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
MAX_ENTRY_BYTES = 256 * 1024 * 1024
MAX_MANIFEST_BYTES = 32 * 1024 * 1024
MAX_ENVELOPE_BYTES = 128 * 1024 * 1024
MAX_FLASHCARDS_BYTES = 64 * 1024 * 1024
MAX_PADS = 10_000
MAX_FLASHCARDS = 50_000

# Column limits from database.models.pad_model / flashcard_model.
_NAME_MAX = 100
_FOLDER_MAX = 80
_TAG_MAX = 50
_MAX_TAGS = 50
_SOURCE_TYPE_MAX = 30
_SOURCE_AUTHOR_MAX = 200
_SOURCE_TRANSFORM_MAX = 60
_THUMBNAIL_MAX = 4096
_PAD_TITLE_MAX = 200


@dataclass
class RestoreIssue:
    code: str
    message: str
    pad_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.pad_id:
            out["pad_id"] = self.pad_id
        return out


@dataclass
class RestorePad:
    """One validated pad, ready to insert with a fresh id."""

    old_id: str
    display_name: str
    pad_type: str
    data: dict[str, Any]
    folder: Optional[str]
    tags: list[str]
    theme: Optional[str]
    thumbnail_url: Optional[str]
    source_url: Optional[str]
    source_type: Optional[str]
    source_author: Optional[str]
    source_transform: Optional[str]
    ingested_at: Optional[datetime]
    created_at: Optional[datetime]
    deleted_at: Optional[datetime]

    @property
    def trashed(self) -> bool:
        return self.deleted_at is not None


@dataclass
class RestoreFlashcard:
    old_pad_id: Optional[str]
    pad_title: Optional[str]
    question: str
    answer: str
    source_excerpt: Optional[str]
    source_timestamp_seconds: Optional[float]
    origin: str
    due_day: int
    stability: float
    difficulty: float
    reps: int
    lapses: int
    state: str
    last_review_day: int


@dataclass
class RestorePlan:
    exported_at: Optional[str] = None
    source_username: Optional[str] = None
    pads: list[RestorePad] = field(default_factory=list)
    flashcards: list[RestoreFlashcard] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)
    archive_bytes: int = 0
    uncompressed_bytes: int = 0
    errors: list[RestoreIssue] = field(default_factory=list)
    warnings: list[RestoreIssue] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.errors

    @property
    def active_pads(self) -> int:
        return sum(1 for pad in self.pads if not pad.trashed)

    @property
    def trashed_pads(self) -> int:
        return sum(1 for pad in self.pads if pad.trashed)

    def summary(self) -> dict[str, Any]:
        """JSON-able dry-run preview (no pad data, no secrets)."""
        by_type: dict[str, int] = {}
        for pad in self.pads:
            by_type[pad.pad_type] = by_type.get(pad.pad_type, 0) + 1
        folders = sorted({pad.folder for pad in self.pads if pad.folder})
        return {
            "valid": self.valid,
            "schema": EXPORT_SCHEMA,
            "exported_at": self.exported_at,
            "source_username": self.source_username,
            "archive_bytes": self.archive_bytes,
            "uncompressed_bytes": self.uncompressed_bytes,
            "counts": {
                "pads": len(self.pads),
                "active_pads": self.active_pads,
                "trashed_pads": self.trashed_pads,
                "flashcards": len(self.flashcards),
                "folders": len(folders),
            },
            "pads_by_type": by_type,
            "folders": folders,
            "errors": [issue.to_dict() for issue in self.errors],
            "warnings": [issue.to_dict() for issue in self.warnings],
        }


# Kept in sync with application.sync_blocks._SYNC_REF_RE (same
# ![[sync:<uuid>]] syntax); duplicated here so this module stays
# import-light (no DB models, no SQLAlchemy) as its docstring promises.
_SYNC_REF_RE = re.compile(
    r"!\[\[sync:([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\]\]"
)


def remap_sync_block_refs(data: Any, id_map: dict[str, str]) -> Any:
    """Rewrite every ``![[sync:<old-id>]]`` ref anywhere in ``data``.

    ``id_map`` is ``{old archive id (lowercase str): new id (str)}`` for
    every pad restored together with this one. Walks the whole structure
    (bounded by the per-envelope size cap already enforced at parse time),
    since the reference can sit inside a document body, a kanban card, or
    any other nested text field.
    """
    if isinstance(data, dict):
        return {key: remap_sync_block_refs(value, id_map) for key, value in data.items()}
    if isinstance(data, list):
        return [remap_sync_block_refs(item, id_map) for item in data]
    if isinstance(data, str) and "![[sync:" in data:
        def _sub(match: "re.Match[str]") -> str:
            new_id = id_map.get(match.group(1).lower())
            return f"![[sync:{new_id}]]" if new_id else match.group(0)

        return _SYNC_REF_RE.sub(_sub, data)
    return data


def _parse_dt(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _clean_str(
    value: Any, max_len: int, *, plan: RestorePlan, code: str, label: str,
    pad_id: Optional[str] = None,
) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        plan.warnings.append(
            RestoreIssue(code, f"{label}: expected text, ignored", pad_id)
        )
        return None
    value = value.strip()
    if not value:
        return None
    if len(value) > max_len:
        plan.warnings.append(
            RestoreIssue(code, f"{label}: truncated to {max_len} characters", pad_id)
        )
        value = value[:max_len]
    return value


def _finite_number(value: Any, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    number = float(value)
    return number if math.isfinite(number) else default


def _non_negative_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    if not math.isfinite(float(value)):
        return default
    return max(0, int(value))


def _read_json_entry(
    zf: zipfile.ZipFile, name: str, max_bytes: int, plan: RestorePlan, label: str,
    pad_id: Optional[str] = None,
) -> Optional[Any]:
    try:
        info = zf.getinfo(name)
    except KeyError:
        plan.errors.append(
            RestoreIssue("missing_file", f"{label}: {name} is missing from the archive", pad_id)
        )
        return None
    if info.file_size > max_bytes:
        plan.errors.append(
            RestoreIssue("file_too_large", f"{label}: {name} exceeds {max_bytes} bytes", pad_id)
        )
        return None
    try:
        raw = zf.read(name)
    except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
        plan.errors.append(
            RestoreIssue("unreadable_file", f"{label}: cannot read {name} ({exc})", pad_id)
        )
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        plan.errors.append(
            RestoreIssue("invalid_json", f"{label}: {name} is not valid JSON ({exc})", pad_id)
        )
        return None


def _validate_pad(
    zf: zipfile.ZipFile, entry: Any, plan: RestorePlan, seen_ids: set[str]
) -> Optional[RestorePad]:
    if not isinstance(entry, dict):
        plan.errors.append(RestoreIssue("invalid_manifest", "manifest pad entry is not an object"))
        return None
    old_id = entry.get("id")
    if not isinstance(old_id, str) or not old_id:
        plan.errors.append(RestoreIssue("invalid_manifest", "manifest pad entry has no id"))
        return None
    if old_id in seen_ids:
        plan.errors.append(
            RestoreIssue("duplicate_pad", f"pad {old_id} appears twice in the manifest", old_id)
        )
        return None
    seen_ids.add(old_id)

    envelope_file = entry.get("envelope_file") or entry.get("file")
    if not isinstance(envelope_file, str) or not envelope_file:
        plan.errors.append(
            RestoreIssue("invalid_manifest", f"pad {old_id} has no envelope file in the manifest", old_id)
        )
        return None
    envelope = _read_json_entry(
        zf, envelope_file, MAX_ENVELOPE_BYTES, plan, f"pad {old_id}", old_id
    )
    if envelope is None:
        return None
    if not isinstance(envelope, dict) or envelope.get("schema") != PAD_ENVELOPE_SCHEMA:
        plan.errors.append(
            RestoreIssue(
                "invalid_envelope",
                f"pad {old_id}: envelope schema is not {PAD_ENVELOPE_SCHEMA}",
                old_id,
            )
        )
        return None
    meta = envelope.get("pad")
    data = envelope.get("data")
    if not isinstance(meta, dict):
        plan.errors.append(
            RestoreIssue("invalid_envelope", f"pad {old_id}: envelope has no pad metadata", old_id)
        )
        return None
    if not isinstance(data, dict):
        plan.errors.append(
            RestoreIssue("invalid_envelope", f"pad {old_id}: pad data is not a JSON object", old_id)
        )
        return None
    if meta.get("id") not in (None, old_id):
        plan.warnings.append(
            RestoreIssue(
                "id_mismatch",
                f"pad {old_id}: envelope id differs from the manifest; manifest id kept for flashcard provenance",
                old_id,
            )
        )

    pad_type = meta.get("pad_type") or "canvas"
    if pad_type not in KNOWN_PAD_TYPES:
        plan.errors.append(
            RestoreIssue("unknown_pad_type", f"pad {old_id}: unknown pad_type {pad_type!r}", old_id)
        )
        return None

    name = _clean_str(
        meta.get("display_name"), _NAME_MAX,
        plan=plan, code="name_truncated", label=f"pad {old_id} name", pad_id=old_id,
    )
    if name is None:
        plan.warnings.append(
            RestoreIssue("missing_name", f"pad {old_id}: no name, restored as 'Untitled'", old_id)
        )
        name = "Untitled"

    raw_tags = meta.get("tags")
    tags: list[str] = []
    if isinstance(raw_tags, list):
        for tag in raw_tags[:_MAX_TAGS]:
            cleaned = _clean_str(
                tag, _TAG_MAX, plan=plan, code="tag_truncated",
                label=f"pad {old_id} tag", pad_id=old_id,
            )
            if cleaned and cleaned not in tags:
                tags.append(cleaned)
    elif raw_tags is not None:
        plan.warnings.append(
            RestoreIssue("invalid_tags", f"pad {old_id}: tags ignored (not a list)", old_id)
        )

    theme = meta.get("theme") if meta.get("theme") in ("light", "dark") else None
    if meta.get("sharing_policy") not in (None, "private"):
        plan.warnings.append(
            RestoreIssue(
                "sharing_not_restored",
                f"pad {old_id}: sharing policy {meta.get('sharing_policy')!r} not restored; pad is private",
                old_id,
            )
        )

    return RestorePad(
        old_id=old_id,
        display_name=name,
        pad_type=pad_type,
        data=data,
        folder=_clean_str(
            meta.get("folder"), _FOLDER_MAX, plan=plan, code="folder_truncated",
            label=f"pad {old_id} folder", pad_id=old_id,
        ),
        tags=tags,
        theme=theme,
        thumbnail_url=_clean_str(
            meta.get("thumbnail_url"), _THUMBNAIL_MAX, plan=plan,
            code="thumbnail_dropped", label=f"pad {old_id} thumbnail", pad_id=old_id,
        ),
        source_url=_clean_str(
            meta.get("source_url"), 4096, plan=plan, code="source_truncated",
            label=f"pad {old_id} source_url", pad_id=old_id,
        ),
        source_type=_clean_str(
            meta.get("source_type"), _SOURCE_TYPE_MAX, plan=plan,
            code="source_truncated", label=f"pad {old_id} source_type", pad_id=old_id,
        ),
        source_author=_clean_str(
            meta.get("source_author"), _SOURCE_AUTHOR_MAX, plan=plan,
            code="source_truncated", label=f"pad {old_id} source_author", pad_id=old_id,
        ),
        source_transform=_clean_str(
            meta.get("source_transform"), _SOURCE_TRANSFORM_MAX, plan=plan,
            code="source_truncated", label=f"pad {old_id} source_transform", pad_id=old_id,
        ),
        ingested_at=_parse_dt(meta.get("ingested_at")),
        created_at=_parse_dt(meta.get("created_at")),
        deleted_at=_parse_dt(meta.get("deleted_at")),
    )


def _validate_flashcards(zf: zipfile.ZipFile, names: set[str], plan: RestorePlan) -> None:
    if "flashcards.json" not in names:
        return
    payload = _read_json_entry(zf, "flashcards.json", MAX_FLASHCARDS_BYTES, plan, "flashcards")
    if payload is None:
        return
    if not isinstance(payload, dict) or payload.get("schema") != FLASHCARDS_EXPORT_SCHEMA:
        plan.errors.append(
            RestoreIssue("invalid_flashcards", f"flashcards.json schema is not {FLASHCARDS_EXPORT_SCHEMA}")
        )
        return
    cards = payload.get("cards")
    if not isinstance(cards, list):
        plan.errors.append(RestoreIssue("invalid_flashcards", "flashcards.json cards is not a list"))
        return
    if len(cards) > MAX_FLASHCARDS:
        plan.errors.append(
            RestoreIssue("too_many_flashcards", f"archive holds {len(cards)} flashcards (max {MAX_FLASHCARDS})")
        )
        return
    skipped = 0
    for card in cards:
        if not isinstance(card, dict):
            skipped += 1
            continue
        question = card.get("question")
        answer = card.get("answer")
        if not isinstance(question, str) or not question.strip():
            skipped += 1
            continue
        if not isinstance(answer, str) or not answer.strip():
            skipped += 1
            continue
        origin = card.get("origin")
        plan.flashcards.append(
            RestoreFlashcard(
                old_pad_id=card.get("pad_id") if isinstance(card.get("pad_id"), str) else None,
                pad_title=_clean_str(
                    card.get("pad_title"), _PAD_TITLE_MAX, plan=plan,
                    code="flashcard_truncated", label="flashcard pad_title",
                ),
                question=question,
                answer=answer,
                source_excerpt=card.get("source_excerpt")
                if isinstance(card.get("source_excerpt"), str)
                else None,
                source_timestamp_seconds=(
                    _finite_number(card.get("source_timestamp_seconds"), 0.0)
                    if card.get("source_timestamp_seconds") is not None
                    else None
                ),
                origin=origin if origin in ("extract", "generated", "quiz", "manual", "import") else "import",
                due_day=_non_negative_int(card.get("due_day")),
                stability=max(0.0, _finite_number(card.get("stability"), 0.0)),
                difficulty=max(0.0, _finite_number(card.get("difficulty"), 0.0)),
                reps=_non_negative_int(card.get("reps")),
                lapses=_non_negative_int(card.get("lapses")),
                state=card.get("state")
                if card.get("state") in ("new", "learning", "review", "relearning")
                else "new",
                last_review_day=_non_negative_int(card.get("last_review_day")),
            )
        )
    if skipped:
        plan.warnings.append(
            RestoreIssue("flashcards_skipped", f"{skipped} flashcard(s) skipped (missing question/answer)")
        )


def _validate_user_folders(zf: zipfile.ZipFile, names: set[str], plan: RestorePlan) -> None:
    if "user.json" not in names:
        return
    payload = _read_json_entry(zf, "user.json", MAX_MANIFEST_BYTES, plan, "user")
    if payload is None:
        return
    if not isinstance(payload, dict) or payload.get("schema") != USER_EXPORT_SCHEMA:
        plan.warnings.append(
            RestoreIssue("invalid_user", "user.json ignored (unexpected schema); folders not restored from it")
        )
        return
    user = payload.get("user")
    folders = user.get("folders") if isinstance(user, dict) else None
    if not isinstance(folders, list):
        return
    for folder in folders:
        cleaned = _clean_str(
            folder, _FOLDER_MAX, plan=plan, code="folder_truncated", label="user folder"
        )
        if cleaned and cleaned not in plan.folders:
            plan.folders.append(cleaned)


def parse_restore_archive(raw: bytes) -> RestorePlan:
    """Validate an export ZIP and return the restore plan (never raises).

    Every problem lands in ``plan.errors`` / ``plan.warnings`` so the
    dry-run preview can show them all at once; the caller must refuse to
    write anything while ``plan.valid`` is false.
    """
    plan = RestorePlan(archive_bytes=len(raw))
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        plan.errors.append(
            RestoreIssue("not_a_zip", "file is not a ZIP archive (expected an Alcove export .zip)")
        )
        return plan

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ENTRIES:
            plan.errors.append(
                RestoreIssue("too_many_entries", f"archive holds {len(infos)} entries (max {MAX_ENTRIES})")
            )
            return plan
        names: set[str] = set()
        for info in infos:
            name = info.filename
            if name.endswith("/"):
                continue
            if name in names:
                plan.errors.append(
                    RestoreIssue("duplicate_entry", f"archive entry {name} appears twice")
                )
                return plan
            names.add(name)
            # We never extract to disk, but a traversal/absolute path means
            # this is not an archive our exporter produced: refuse it.
            if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/"):
                plan.errors.append(
                    RestoreIssue("unsafe_path", f"archive entry {name} has an unsafe path")
                )
                return plan
            if info.flag_bits & 0x1:
                plan.errors.append(
                    RestoreIssue("encrypted_entry", f"archive entry {name} is encrypted")
                )
                return plan
            if info.file_size > MAX_ENTRY_BYTES:
                plan.errors.append(
                    RestoreIssue(
                        "entry_too_large",
                        f"archive entry {name} is {info.file_size} bytes (max {MAX_ENTRY_BYTES})",
                    )
                )
                return plan
            plan.uncompressed_bytes += info.file_size
        if plan.uncompressed_bytes > MAX_UNCOMPRESSED_BYTES:
            plan.errors.append(
                RestoreIssue(
                    "archive_too_large",
                    f"archive expands to {plan.uncompressed_bytes} bytes (max {MAX_UNCOMPRESSED_BYTES})",
                )
            )
            return plan

        manifest = _read_json_entry(zf, "manifest.json", MAX_MANIFEST_BYTES, plan, "manifest")
        if manifest is None:
            return plan
        if not isinstance(manifest, dict) or manifest.get("schema") != EXPORT_SCHEMA:
            plan.errors.append(
                RestoreIssue(
                    "invalid_manifest",
                    f"manifest.json schema is not {EXPORT_SCHEMA}; only Alcove export archives can be restored",
                )
            )
            return plan
        plan.exported_at = manifest.get("exported_at") if isinstance(manifest.get("exported_at"), str) else None
        manifest_user = manifest.get("user")
        if isinstance(manifest_user, dict) and isinstance(manifest_user.get("username"), str):
            plan.source_username = manifest_user["username"]

        entries = manifest.get("pads")
        if not isinstance(entries, list):
            plan.errors.append(RestoreIssue("invalid_manifest", "manifest pads is not a list"))
            return plan
        if len(entries) > MAX_PADS:
            plan.errors.append(
                RestoreIssue("too_many_pads", f"archive holds {len(entries)} pads (max {MAX_PADS})")
            )
            return plan

        seen_ids: set[str] = set()
        for entry in entries:
            pad = _validate_pad(zf, entry, plan, seen_ids)
            if pad is not None:
                plan.pads.append(pad)

        _validate_flashcards(zf, names, plan)
        _validate_user_folders(zf, names, plan)
    return plan
