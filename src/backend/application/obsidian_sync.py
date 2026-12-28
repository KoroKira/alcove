"""Obsidian vault synchronization API (issue #64).

Lot 1 (server side): a scoped API token (``pads:read`` /
``pads:write``) lets an Obsidian plugin

- fetch a *manifest* of the caller's own Markdown document pads
  (vault-relative path, SHA-256 content hash, version timestamp),
- *pull* one pad's Markdown verbatim (wikilinks untouched), and
- *push* edited Markdown back with optimistic concurrency: the client
  sends the ``base_hash`` it started from, and the server answers
  ``409 conflict`` instead of overwriting when the pad moved on.
  There is no silent overwrite path: a push either matches the
  current server hash, is a no-op (content already identical), or
  conflicts.

Lot 3 (attachments): Alcove has no file-storage upload endpoint, so a
document pad's attachments live inline in the Markdown as base64
``data:`` URIs (the paste-image path and the vault importer both embed
that way, bounded by the 2 MB pad cap). That inline form is the
*canonical* server form. The plugin transforms at the vault boundary:
pull extracts supported data URIs to real vault files and rewrites the
links, push re-embeds referenced vault files before hashing/pushing,
so ``content_hash`` always covers the canonical form on both sides.

The server side of that contract lives here:

- every manifest/pull/push entry carries an ``attachments``
  inventory (name hint, MIME, decoded size, SHA-256 of the bytes,
  occurrence count) extracted from the Markdown, plus
  ``attachment_warnings`` for embedded data URIs that cannot sync as
  files (unsupported MIME such as ``image/svg+xml``/``text/html``,
  non-base64 encoding, malformed base64, decoded size over
  ``MAX_ATTACHMENT_BYTES``, more than ``MAX_ATTACHMENTS_PER_PAD``
  occurrences). Warnings are explicit; nothing is silently dropped —
  the data URI stays verbatim in the content either way.
- push validates *new* data URIs: a newly introduced unsupported,
  malformed or oversized attachment is rejected ``422`` with the
  problem codes in ``detail.details.attachment_problems`` and nothing
  is written. Data URIs already present verbatim in the current
  server content are grandfathered (same legacy philosophy as the pad
  schema, #27): editing the text around a pre-existing attachment
  never forces deleting it, it only keeps surfacing as a warning.

Deliberately out of scope (see docs/OBSIDIAN_SYNC.md): deletions /
renames propagating (attachment files included), creating pads from
the vault (``POST /api/v1/pads`` already covers creation),
shared-with-me pads (manifest is own pads only, so a sync token can
never pull someone else's public pad into a vault and then fail to
push it back), server-side file storage for attachments over the
inline bound, and any three-way merge — conflicts are reported,
never auto-resolved server-side.
"""

import asyncio
import base64
import binascii
import hashlib
import re
from datetime import datetime, timezone
from typing import Any, Iterable, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from application.authorization import authorize_read
from application.errors import (
    ConflictError,
    ResourceNotFoundError,
    ValidationError,
)
from application.pad_writes import MAX_DATA_BYTES, PadWriteService
from application.principal import Principal
from database.models import PadStore

# A base_hash is the lowercase hex SHA-256 of the Markdown the client
# last synced. Anything else is a client bug, rejected before any read.
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
# Characters that must never reach a vault-relative path segment:
# separators (traversal / accidental nesting), NUL and other controls,
# and the set Windows/Obsidian reject in file names.
_UNSAFE_SEGMENT_CHARS = re.compile(r'[/\\<>:"|?*\x00-\x1f]')

# Attachment bounds, mirrored by the vault importer
# (src/frontend/src/lib/obsidianImport.ts) and the plugin
# (integrations/obsidian-plugin/src/sync-core.ts). The decoded bound
# keeps one attachment's base64 form (~1.87 MB) inside the 2 MB pad
# cap with room for text; anything larger needs server file storage,
# which does not exist yet, so it is reported, never truncated.
MAX_ATTACHMENT_BYTES = 1_400_000
MAX_ATTACHMENTS_PER_PAD = 100

# The exact MIME set the Markdown sanitizer lets render as an
# attachment (src/frontend/src/lib/markdownSanitize.ts) and the
# importer can embed. Script-bearing types (image/svg+xml, text/html)
# are deliberately absent.
ATTACHMENT_MIME_TO_EXT = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/avif": "avif",
    "image/bmp": "bmp",
    "application/pdf": "pdf",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/ogg": "ogg",
    "video/mp4": "mp4",
    "video/webm": "webm",
}
ALLOWED_ATTACHMENT_MIME = frozenset(ATTACHMENT_MIME_TO_EXT)

# Data URIs are only attachments where Markdown/HTML actually loads
# them: a link/image destination or a src/href attribute. A data URI
# quoted in a code block is documentation, not an attachment, and is
# neither inventoried nor rejected.
_MD_DATA_LINK_RE = re.compile(
    r'(!?)\[([^\]]*)\]\(\s*(data:[^)\s]+?)(?:\s+"[^"]*")?\s*\)'
)
_HTML_DATA_ATTR_RE = re.compile(
    r"""(?:src|href)\s*=\s*["'](data:[^"']+)["']""", re.IGNORECASE
)
_DATA_URI_RE = re.compile(r"data:([^;,]*)(;base64)?,(.*)$", re.IGNORECASE | re.DOTALL)


def content_hash(markdown: str) -> str:
    """SHA-256 of the exact Markdown bytes (UTF-8), hex encoded."""
    return hashlib.sha256(markdown.encode("utf-8")).hexdigest()


def markdown_of(pad: Any) -> Optional[str]:
    """Verbatim Markdown of a document pad, or None if not syncable.

    Only ``document`` pads whose stored format is Markdown (or unset,
    the legacy default) sync. Other pad types have no faithful
    Markdown representation and are excluded rather than lossy-exported.
    """
    if getattr(pad, "pad_type", None) != "document":
        return None
    data = getattr(pad, "data", None)
    if not isinstance(data, dict):
        return None
    if data.get("format") not in (None, "markdown"):
        return None
    content = data.get("content", "")
    return content if isinstance(content, str) else None


def _safe_segment(raw: Any, fallback: str) -> str:
    segment = _UNSAFE_SEGMENT_CHARS.sub("-", str(raw or ""))
    # Collapse whitespace, then strip dots/spaces at the edges so a
    # segment can never be "", "." or ".." (path traversal) and never
    # ends with a dot/space (invalid on Windows).
    segment = " ".join(segment.split()).strip(". ")
    return segment or fallback


def vault_path(pad: Any) -> str:
    """Vault-relative ``.md`` path suggested for a pad.

    ``folder`` (already a slash path like ``Projects/Launch`` from the
    vault importer) becomes directories; ``display_name`` becomes the
    file name. Every segment is sanitized, so the result is always a
    relative path with no ``..`` component.
    """
    name = _safe_segment(getattr(pad, "display_name", ""), "Untitled")
    if name.lower().endswith(".md"):
        name = name[:-3].strip(". ") or "Untitled"
    parts = []
    folder = getattr(pad, "folder", None)
    if folder:
        for raw in str(folder).split("/"):
            if raw.strip():
                parts.append(_safe_segment(raw, "Folder"))
    parts.append(f"{name}.md")
    return "/".join(parts)


def _attachment_name(label: str, mime: str) -> str:
    """File-name hint for an embedded attachment, traversal-safe.

    The Markdown label is the original file name for imported
    attachments (``![photo.png](data:…)``) and a generic word for
    pasted images (``![image](data:…)``). Keep a sanitized stem and
    force the extension that matches the MIME type, so the hint can
    never smuggle a different type or a path.
    """
    ext = ATTACHMENT_MIME_TO_EXT[mime]
    base = str(label or "").replace("\\", "/").split("/")[-1].strip()
    stem = base
    if "." in base:
        candidate, _, suffix = base.rpartition(".")
        # Only strip a suffix that is a known attachment extension;
        # "archive.tar" keeps its stem intact and gains the real ext.
        if suffix.lower() in ATTACHMENT_MIME_TO_EXT.values() or suffix.lower() in (
            "jpeg",
        ):
            stem = candidate
    return f"{_safe_segment(stem, 'attachment')}.{ext}"


def _attachment_occurrences(markdown: str) -> list[dict[str, Any]]:
    """Every embedded data-URI attachment occurrence, in content order.

    Each entry: ``label``, ``uri`` (verbatim, fragment included),
    ``mime``, ``raw`` (decoded bytes or None), ``problem`` (warning /
    rejection code or None) and, when decodable, ``name``/``sha256``.
    """
    found: list[tuple[int, str, str]] = []  # (offset, label, uri)
    for match in _MD_DATA_LINK_RE.finditer(markdown):
        found.append((match.start(), match.group(2), match.group(3)))
    for match in _HTML_DATA_ATTR_RE.finditer(markdown):
        found.append((match.start(), "", match.group(1)))
    found.sort(key=lambda item: item[0])

    occurrences: list[dict[str, Any]] = []
    for _offset, label, uri in found:
        body = uri.partition("#")[0]
        match = _DATA_URI_RE.match(body)
        mime = (match.group(1).lower() if match else "") or "unknown"
        occurrence: dict[str, Any] = {
            "label": label,
            "uri": uri,
            "mime": mime,
            "raw": None,
            "problem": None,
        }
        if mime not in ALLOWED_ATTACHMENT_MIME:
            occurrence["problem"] = f"unsupported_mime:{mime}"
        elif not match or not match.group(2):
            occurrence["problem"] = f"unsupported_encoding:{mime}"
        else:
            payload = match.group(3)
            try:
                raw = base64.b64decode(payload, validate=True)
            except (binascii.Error, ValueError):
                raw = None
            # Canonical base64 only: a payload that does not re-encode
            # to itself (stray padding bits, missing padding) would
            # change bytes on a plugin round-trip, so flag it instead
            # of letting it churn silently.
            if raw is None or base64.b64encode(raw).decode("ascii") != payload:
                occurrence["problem"] = f"malformed_data_uri:{mime}"
            else:
                occurrence["raw"] = raw
                occurrence["name"] = _attachment_name(label, mime)
                occurrence["sha256"] = hashlib.sha256(raw).hexdigest()
                if len(raw) > MAX_ATTACHMENT_BYTES:
                    occurrence["problem"] = (
                        f"oversized_attachment:{occurrence['name']}:{len(raw)}"
                    )
        occurrences.append(occurrence)
    return occurrences


def scan_attachments(markdown: str) -> dict[str, Any]:
    """Attachment inventory + warnings for one pad's Markdown.

    Identical bytes embedded several times are one inventory entry
    with an ``occurrences`` count (the plugin extracts one file).
    Unsupported/malformed data URIs are not inventory entries; they
    are warnings, and the URI itself stays verbatim in the content.
    """
    occurrences = _attachment_occurrences(markdown)
    by_hash: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    for occurrence in occurrences:
        problem = occurrence["problem"]
        if problem and problem not in warnings:
            warnings.append(problem)
        raw = occurrence["raw"]
        if raw is None:
            continue
        entry = by_hash.get(occurrence["sha256"])
        if entry is None:
            entry = {
                "name": occurrence["name"],
                "mime": occurrence["mime"],
                "size_bytes": len(raw),
                "sha256": occurrence["sha256"],
                "occurrences": 0,
            }
            by_hash[occurrence["sha256"]] = entry
        entry["occurrences"] += 1
    if len(occurrences) > MAX_ATTACHMENTS_PER_PAD:
        warnings.append(f"too_many_attachments:{len(occurrences)}")
    attachments = sorted(
        by_hash.values(), key=lambda item: (item["name"].lower(), item["sha256"])
    )
    return {"attachments": attachments, "attachment_warnings": warnings}


def _validate_new_attachments(content: str, current: str) -> None:
    """Reject newly introduced broken/unsupported/oversized attachments.

    Data URIs already present verbatim in ``current`` are grandfathered
    (see module docstring); everything else must be a supported MIME
    type, canonical base64, and within the decoded size bound. The
    occurrence cap only bites when the push grows past it.
    """
    current_occurrences = _attachment_occurrences(current)
    # Grandfather by URI body: retargeting a #fragment (PDF page) on a
    # pre-existing attachment must not turn it into a "new" problem.
    grandfathered = {
        occurrence["uri"].partition("#")[0]
        for occurrence in current_occurrences
    }
    occurrences = _attachment_occurrences(content)
    problems: list[str] = []
    for occurrence in occurrences:
        problem = occurrence["problem"]
        if problem and occurrence["uri"].partition("#")[0] not in grandfathered:
            if problem not in problems:
                problems.append(problem)
    if (
        len(occurrences) > MAX_ATTACHMENTS_PER_PAD
        and len(occurrences) > len(current_occurrences)
    ):
        problems.append(f"too_many_attachments:{len(occurrences)}")
    if problems:
        raise ValidationError(
            "Attachment validation failed; nothing was written. "
            "Supported attachments are base64 data URIs of at most "
            f"{MAX_ATTACHMENT_BYTES} decoded bytes with a MIME type in "
            f"{sorted(ALLOWED_ATTACHMENT_MIME)}.",
            details={"attachment_problems": problems},
        )


def manifest_entry(pad: Any, markdown: str, path: Optional[str] = None) -> dict[str, Any]:
    updated_at = getattr(pad, "updated_at", None)
    version = updated_at.isoformat() if isinstance(updated_at, datetime) else None
    return {
        "pad_id": str(pad.id),
        "path": path or vault_path(pad),
        "display_name": pad.display_name,
        "folder": getattr(pad, "folder", None),
        "tags": list(getattr(pad, "tags", None) or []),
        "content_hash": content_hash(markdown),
        # ``version`` is the pad's updated_at: the same value the v1
        # ETag carries. It changes on every write, including metadata
        # edits that leave the Markdown (and thus the hash) untouched.
        "version": version,
        "updated_at": version,
        "size_bytes": len(markdown.encode("utf-8")),
        # Attachment inventory (lot 3): metadata only, never bytes.
        **scan_attachments(markdown),
    }


def _manifest_entry_for(pad: Any) -> Optional[dict[str, Any]]:
    """One pad's manifest entry, or None when not syncable.

    The Markdown is hashed and scanned for attachments here and
    then dropped: callers keep only the small entry, never the
    content (2026-12-19 robustness lot: the manifest used to hold
    every document pad's Markdown in RAM at once).
    """
    markdown = markdown_of(pad)
    if markdown is None:
        return None
    return manifest_entry(pad, markdown)


def _sort_manifest_entries(
    entries: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Sort entries by path and disambiguate path collisions.

    Deterministic short pad-id suffix on the later entries, so a
    plugin writing files by path never overwrites one pad with
    another. ``pad_id`` remains the identity; ``path`` is a hint.
    """
    entries.sort(key=lambda entry: (entry["path"].lower(), entry["pad_id"]))
    seen: set[str] = set()
    for entry in entries:
        path = entry["path"]
        if path.lower() in seen:
            stem = path[: -len(".md")]
            path = f"{stem} ({entry['pad_id'][:8]}).md"
            suffix = 2
            while path.lower() in seen:
                path = f"{stem} ({entry['pad_id'][:8]}-{suffix}).md"
                suffix += 1
            entry["path"] = path
        seen.add(path.lower())
    return entries


def build_manifest(pads: Iterable[Any]) -> list[dict[str, Any]]:
    """Manifest entries for syncable pads, sorted by path.

    Consumes ``pads`` one at a time; only the entries (hash, size,
    attachment inventory) are retained, never the Markdown.
    """
    entries = []
    for pad in pads:
        entry = _manifest_entry_for(pad)
        if entry is not None:
            entries.append(entry)
    return _sort_manifest_entries(entries)


class ObsidianSyncService:
    """Manifest / pull / push over the caller's own document pads."""

    def __init__(self, session: AsyncSession, writes: Optional[PadWriteService] = None):
        self.session = session
        self.writes = writes or PadWriteService(session)

    async def manifest(self, principal: Principal) -> dict[str, Any]:
        stmt = (
            select(PadStore)
            .where(
                PadStore.owner_id == principal.id,
                PadStore.pad_type == "document",
                PadStore.deleted_at.is_(None),
                # Bound token (#62 strict): manifest confined to its home.
                *([PadStore.workspace_id == principal.workspace_id]
                  if principal.workspace_id is not None else []),
            )
            .order_by(PadStore.created_at)
        )
        # Stream in batches (2026-12-19 robustness lot): hashing +
        # attachment scanning a whole library's Markdown used to
        # load every document pad's `data` at once and run on the
        # event loop. Now at most one batch of pads is resident,
        # its entries are computed off the event loop, and only
        # the small entries accumulate.
        entries: list[dict[str, Any]] = []
        batch: list[Any] = []

        async def flush(batch_pads: list[Any]) -> None:
            def build() -> list[dict[str, Any]]:
                built = []
                for pad in batch_pads:
                    entry = _manifest_entry_for(pad)
                    if entry is not None:
                        built.append(entry)
                return built

            entries.extend(await asyncio.to_thread(build))

        result = await self.session.stream(
            stmt.execution_options(yield_per=50)
        )
        try:
            async for pad in result.scalars():
                batch.append(pad)
                if len(batch) >= 20:
                    await flush(batch)
                    batch = []
                    # Detach the flushed batch so the session
                    # identity map does not retain every pad's
                    # data for the whole manifest.
                    self.session.expunge_all()
            if batch:
                await flush(batch)
        finally:
            await result.close()
        entries = _sort_manifest_entries(entries)
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "count": len(entries),
            "pads": entries,
        }

    async def _get_readable(self, principal: Principal, pad_id: UUID) -> PadStore:
        pad = (await self.session.execute(
            select(PadStore).where(
                PadStore.id == pad_id, PadStore.deleted_at.is_(None)
            )
        )).scalar_one_or_none()
        # Same rule as the v1 pad read: a pad the caller cannot read is
        # indistinguishable from a nonexistent one.
        if pad is None or not await authorize_read(self.session, principal, pad):
            raise ResourceNotFoundError("Pad not found")
        if principal.workspace_id is not None and pad.workspace_id != principal.workspace_id:
            raise ResourceNotFoundError("Pad not found")
        return pad

    async def pull(self, principal: Principal, pad_id: UUID) -> dict[str, Any]:
        pad = await self._get_readable(principal, pad_id)
        markdown = markdown_of(pad)
        if markdown is None:
            raise ValidationError("Pad is not a Markdown document pad")
        return {**manifest_entry(pad, markdown), "content": markdown}

    async def push(
        self,
        principal: Principal,
        pad_id: UUID,
        *,
        content: str,
        base_hash: str,
    ) -> dict[str, Any]:
        """Replace a pad's Markdown iff the server still holds base_hash.

        - ``base_hash`` malformed -> 422, nothing read or written.
        - Server content already equals ``content`` -> no-op success
          (safe retry after a lost response), ``changed: false``.
        - Server hash differs from ``base_hash`` -> 409 with the
          server hash/version in ``details``; nothing is written.
        - New data-URI attachments that are unsupported, malformed or
          oversized -> 422 with ``details.attachment_problems``;
          nothing is written (pre-existing URIs are grandfathered).
        - Otherwise the write goes through PadWriteService.update_data
          with the pad's current ``updated_at`` as the optimistic
          precondition, so a write landing between our read and the
          update still conflicts (409) instead of being overwritten.
          Audit, notifications, webhooks, cache invalidation and
          reindexing are inherited from that path.
        """
        if not _HASH_RE.match(base_hash or ""):
            raise ValidationError("base_hash must be a lowercase hex SHA-256")
        if len(content.encode("utf-8")) > MAX_DATA_BYTES:
            raise ValidationError("Markdown exceeds the 2 MB API limit")

        pad = await self._get_readable(principal, pad_id)
        current = markdown_of(pad)
        if current is None:
            raise ValidationError("Pad is not a Markdown document pad")
        server_hash = content_hash(current)

        if content_hash(content) == server_hash:
            return {**manifest_entry(pad, current), "changed": False}
        if server_hash != base_hash:
            raise ConflictError(
                "The pad changed on the server since base_hash; "
                "pull, merge locally, then push again",
                details={
                    "server_content_hash": server_hash,
                    "server_updated_at": (
                        pad.updated_at.isoformat() if pad.updated_at else None
                    ),
                    "path": vault_path(pad),
                },
            )
        _validate_new_attachments(content, current)

        data = dict(pad.data) if isinstance(pad.data, dict) else {}
        data["content"] = content
        data["format"] = "markdown"
        payload, _ = await self.writes.update_data(
            principal, pad.id, data, pad.updated_at,
            version_reason="api_obsidian_push")
        updated_at = payload.get("updated_at")
        entry = manifest_entry(pad, content)
        entry["version"] = updated_at
        entry["updated_at"] = updated_at
        return {**entry, "changed": True}
