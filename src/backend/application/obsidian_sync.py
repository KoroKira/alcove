"""Obsidian vault synchronization API (issue #64, lot 1: server side).

Bounded, testable first lot: a scoped API token (``pads:read`` /
``pads:write``) lets a future Obsidian plugin

- fetch a *manifest* of the caller's own Markdown document pads
  (vault-relative path, SHA-256 content hash, version timestamp),
- *pull* one pad's Markdown verbatim (wikilinks untouched), and
- *push* edited Markdown back with optimistic concurrency: the client
  sends the ``base_hash`` it started from, and the server answers
  ``409 conflict`` instead of overwriting when the pad moved on.
  There is no silent overwrite path: a push either matches the
  current server hash, is a no-op (content already identical), or
  conflicts.

Deliberately out of scope for this lot (see docs/OBSIDIAN_SYNC.md):
the Obsidian plugin itself, attachments, deletions/renames, creating
pads from the vault (``POST /api/v1/pads`` already covers creation),
shared-with-me pads (manifest is own pads only, so a sync token can
never pull someone else's public pad into a vault and then fail to
push it back), and any three-way merge — conflicts are reported,
never auto-resolved server-side.
"""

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
    }


def build_manifest(pads: Iterable[Any]) -> list[dict[str, Any]]:
    """Manifest entries for syncable pads, sorted by path.

    Path collisions (two pads, same folder + name) are disambiguated
    deterministically with a short pad-id suffix on the later entries,
    so a plugin writing files by path never overwrites one pad with
    another. ``pad_id`` remains the identity; ``path`` is a hint.
    """
    entries = []
    seen: set[str] = set()
    syncable = []
    for pad in pads:
        markdown = markdown_of(pad)
        if markdown is not None:
            syncable.append((pad, markdown))
    syncable.sort(key=lambda item: (vault_path(item[0]).lower(), str(item[0].id)))
    for pad, markdown in syncable:
        path = vault_path(pad)
        if path.lower() in seen:
            stem = path[: -len(".md")]
            path = f"{stem} ({str(pad.id)[:8]}).md"
            suffix = 2
            while path.lower() in seen:
                path = f"{stem} ({str(pad.id)[:8]}-{suffix}).md"
                suffix += 1
        seen.add(path.lower())
        entries.append(manifest_entry(pad, markdown, path=path))
    return entries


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
            )
            .order_by(PadStore.created_at)
        )
        pads = list((await self.session.execute(stmt)).scalars().all())
        entries = build_manifest(pads)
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

        data = dict(pad.data) if isinstance(pad.data, dict) else {}
        data["content"] = content
        data["format"] = "markdown"
        payload, _ = await self.writes.update_data(
            principal, pad.id, data, pad.updated_at
        )
        updated_at = payload.get("updated_at")
        entry = manifest_entry(pad, content)
        entry["version"] = updated_at
        entry["updated_at"] = updated_at
        return {**entry, "changed": True}
