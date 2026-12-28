"""Synchronized blocks (#464): one reusable source, embedded in N pads.

Model (deliberately no new table / migration): a sync block is a pad of
type ``sync_block`` whose ``data`` is ``{content, format: "markdown",
sync_block: {version: 1}}``. Host documents reference it by stable id,
never by title, with ``![[sync:<uuid>]]`` — renaming the source cannot
break an embed, and two blocks may share a title. The legacy
``![[pad-name]]`` transclusion is untouched.

Rights are the source pad's own rights, resolved server-side on every
resolve: a caller who cannot read the source gets the exact same
``unavailable`` tombstone as for a purged or never-existing id, so the
embed leaks neither title nor content nor existence. A trashed source
answers ``deleted`` only to a caller who could read it before the
trash (membership rows survive trashing); everyone else still gets
``unavailable``.

The source is not a library pad: it is excluded from the pad index,
dashboard previews, full-text search, the knowledge graph (nodes,
themes, concepts), RAG text extraction / indexing and MCP listing /
search. The owner's whole-library export keeps it (lossless exit door,
as a ``.md`` + envelope); a host pad's export contains only the
reference syntax, never the expanded source content.

Editing goes through :func:`update_sync_block`, which snapshots the
previous state into the existing ``pad_versions`` history before the
write, so block history is the pad history the app already has.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID, uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from application.authorization import PadAction, authorize, authorize_many
from application.errors import (
    ConflictError,
    PermissionDeniedError,
    ResourceNotFoundError,
    ValidationError,
)
from application.membership import MembershipService
from database.models import PadStore
from database.models.version_model import PadVersion
from domain.pad_schema import SYNC_BLOCK_PAD_TYPE
SYNC_BLOCK_VERSION = 1
# A block is a reusable fragment, not a whole document: bound it well
# below the 2 MB pad cap so one resolve batch stays cheap.
MAX_SYNC_BLOCK_CONTENT_CHARS = 200_000
MAX_RESOLVE_IDS = 50
MAX_LIST_BLOCKS = 100
MAX_USAGES = 50

_SYNC_REF_RE = re.compile(
    r"!\[\[sync:([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\]\]"
)


def is_sync_block(pad: Any) -> bool:
    return getattr(pad, "pad_type", None) == SYNC_BLOCK_PAD_TYPE


def not_sync_block_condition():
    """SQL predicate keeping sync-block sources out of library surfaces."""
    return or_(
        PadStore.pad_type.is_(None),
        PadStore.pad_type != SYNC_BLOCK_PAD_TYPE,
    )


def sync_block_syntax(block_id: UUID | str) -> str:
    return f"![[sync:{block_id}]]"


def parse_sync_block_refs(content: str) -> list[UUID]:
    """Distinct referenced block ids, in first-appearance order."""
    seen: dict[UUID, None] = {}
    for match in _SYNC_REF_RE.finditer(content or ""):
        try:
            seen.setdefault(UUID(match.group(1)), None)
        except ValueError:  # pragma: no cover - regex already pins shape
            continue
    return list(seen)


def sync_block_data(content: str) -> dict[str, Any]:
    return {
        "content": content,
        "format": "markdown",
        "sync_block": {"version": SYNC_BLOCK_VERSION},
    }


def _clean_title(title: Optional[str]) -> str:
    name = " ".join((title or "").strip().split())
    if not 1 <= len(name) <= 100:
        raise ValidationError("title must contain between 1 and 100 characters")
    return name


def _clean_content(content: Optional[str], *, block_id: Optional[UUID] = None) -> str:
    text = content or ""
    if len(text) > MAX_SYNC_BLOCK_CONTENT_CHARS:
        raise ValidationError(
            f"sync block content exceeds {MAX_SYNC_BLOCK_CONTENT_CHARS} characters"
        )
    if block_id is not None and block_id in parse_sync_block_refs(text):
        raise ValidationError("a sync block cannot embed itself")
    return text


def _serialize(block: PadStore, *, can_write: bool, with_content: bool) -> dict[str, Any]:
    data = block.data if isinstance(block.data, dict) else {}
    out: dict[str, Any] = {
        "id": str(block.id),
        "title": block.display_name,
        "updated_at": block.updated_at.isoformat() if block.updated_at else None,
        "workspace_id": str(block.workspace_id) if block.workspace_id else None,
        "can_write": can_write,
    }
    if with_content:
        content = data.get("content")
        out["content"] = content if isinstance(content, str) else ""
    return out


async def create_sync_block(
    session: AsyncSession,
    user_id: UUID,
    *,
    title: str,
    content: str = "",
    workspace_id: Optional[UUID] = None,
) -> dict[str, Any]:
    """Create a private sync-block source in exactly one workspace.

    ``workspace_id`` is the host pad's home when the caller supplies it
    (editor role required there, non-member = 404 via
    ``resolve_creation_workspace``); absent, the active/default
    workspace rules of ordinary pad creation apply.
    """
    from application.workspaces import resolve_creation_workspace

    name = _clean_title(title)
    text = _clean_content(content)
    home = await resolve_creation_workspace(session, user_id, workspace_id)
    block = PadStore(
        id=uuid4(),
        owner_id=user_id,
        display_name=name,
        data=sync_block_data(text),
        sharing_policy="private",
        whitelist=[],
        pad_type=SYNC_BLOCK_PAD_TYPE,
        folder=None,
        tags=[],
        created_via="session",
        workspace_id=home,
    )
    session.add(block)
    await session.flush()
    await MembershipService(session).ensure_owner(block.id, user_id)
    await session.commit()
    await session.refresh(block)
    return _serialize(block, can_write=True, with_content=True)


async def list_sync_blocks(
    session: AsyncSession,
    user_id: UUID,
    *,
    workspace_id: Optional[UUID] = None,
    limit: int = MAX_LIST_BLOCKS,
) -> list[dict[str, Any]]:
    """Readable sync blocks for the insertion picker (no content)."""
    from application.pads import PadQueryService

    limit = max(1, min(limit, MAX_LIST_BLOCKS))
    stmt = (
        select(PadStore)
        .where(
            PadQueryService.readable_filter(user_id, workspace_id),
            PadStore.pad_type == SYNC_BLOCK_PAD_TYPE,
        )
        .order_by(PadStore.updated_at.desc(), PadStore.id.desc())
        .limit(limit)
    )
    blocks = list((await session.execute(stmt)).scalars().all())
    writable = await authorize_many(session, user_id, blocks, PadAction.WRITE)
    return [
        _serialize(block, can_write=can, with_content=False)
        for block, can in zip(blocks, writable)
    ]


async def resolve_sync_blocks(
    session: AsyncSession,
    user_id: UUID,
    block_ids: list[UUID],
    *,
    workspace_id: Optional[UUID] = None,
) -> list[dict[str, Any]]:
    """Resolve embeds for display, one entry per requested id, in order.

    Constant query count whatever the batch size (one pad select, two
    batched authorization passes). ``workspace_id`` narrows to blocks
    homed in that workspace: a block from another workspace answers
    ``unavailable`` even to its owner, mirroring scoped reads (#62).
    """
    if len(block_ids) > MAX_RESOLVE_IDS:
        raise ValidationError(f"at most {MAX_RESOLVE_IDS} sync blocks per resolve")
    unique = list(dict.fromkeys(block_ids))
    if not unique:
        return []
    rows = list((await session.execute(
        select(PadStore).where(
            PadStore.id.in_(unique),
            PadStore.pad_type == SYNC_BLOCK_PAD_TYPE,
        )
    )).scalars().all())
    by_id = {row.id: row for row in rows}
    readable = await authorize_many(session, user_id, rows, PadAction.READ)
    writable = await authorize_many(session, user_id, rows, PadAction.WRITE)
    rights = {
        row.id: (can_read, can_write)
        for row, can_read, can_write in zip(rows, readable, writable)
    }
    results: list[dict[str, Any]] = []
    for block_id in block_ids:
        block = by_id.get(block_id)
        can_read, can_write = rights.get(block_id, (False, False))
        if (
            block is None
            or not can_read
            or (workspace_id is not None and block.workspace_id != workspace_id)
        ):
            # Forbidden, purged, wrong workspace and never-existing are
            # indistinguishable: no title, no content, no existence.
            results.append({"id": str(block_id), "status": "unavailable"})
        elif block.deleted_at is not None:
            results.append({"id": str(block_id), "status": "deleted"})
        else:
            results.append({
                "id": str(block_id),
                "status": "ok",
                **_serialize(block, can_write=can_write, with_content=True),
            })
    return results


async def get_sync_block_detail(
    session: AsyncSession,
    user_id: UUID,
    block_id: UUID,
) -> dict[str, Any]:
    """One readable block plus the readable host pads embedding it.

    Usages come from the materialized ``wikilinks`` groups (the host's
    ``sync:<id>`` reference is one of them); hosts whose groups were
    never materialized are scanned from ``data`` in a bounded batch,
    exactly like backlink candidates. Only hosts the caller can read
    are named, and an unreadable / missing / trashed block is a plain
    404 so existence never leaks through this endpoint either.
    """
    from application.pads import PadQueryService

    block = (await session.execute(
        select(PadStore).where(
            PadStore.id == block_id,
            PadStore.pad_type == SYNC_BLOCK_PAD_TYPE,
            PadStore.deleted_at.is_(None),
        )
    )).scalar_one_or_none()
    if block is None or not await authorize(session, user_id, block, PadAction.READ):
        raise ResourceNotFoundError("Sync block not found")
    can_write = await authorize(session, user_id, block, PadAction.WRITE)

    target = f"sync:{block_id}"
    host_rows = (await session.execute(
        select(
            PadStore.id,
            PadStore.display_name,
            PadStore.wikilinks,
            PadStore.wikilinks_computed,
        )
        .where(
            PadQueryService.readable_filter(user_id),
            PadStore.pad_type == "document",
            PadStore.id != block_id,
            # Materialized hosts are probed in SQL (array membership);
            # only legacy uncomputed rows cross the wire for the
            # bounded Python scan below.
            or_(
                PadStore.wikilinks.any(target),
                PadStore.wikilinks_computed.is_(False),
            ),
        )
        .order_by(PadStore.updated_at.desc(), PadStore.id.desc())
        .limit(1000)
    )).all()
    usages: list[dict[str, Any]] = []
    uncomputed_ids: list[UUID] = []
    names: dict[UUID, str] = {}
    for row in host_rows:
        names[row.id] = row.display_name
        if row.wikilinks_computed:
            if target in (row.wikilinks or []):
                usages.append({"id": str(row.id), "title": row.display_name})
        else:
            uncomputed_ids.append(row.id)
    if uncomputed_ids and len(usages) < MAX_USAGES:
        # Legacy rows only (pre-trigger): bounded scan of their data.
        data_rows = (await session.execute(
            select(PadStore.id, PadStore.data)
            .where(PadStore.id.in_(uncomputed_ids[:500]))
        )).all()
        for host_id, data in data_rows:
            content = data.get("content") if isinstance(data, dict) else None
            if isinstance(content, str) and block_id in parse_sync_block_refs(content):
                usages.append({"id": str(host_id), "title": names.get(host_id, "")})
    detail = _serialize(block, can_write=can_write, with_content=True)
    detail["usages"] = usages[:MAX_USAGES]
    detail["usage_count"] = len(usages)
    return detail


async def update_sync_block(
    session: AsyncSession,
    user_id: UUID,
    block_id: UUID,
    *,
    title: Optional[str] = None,
    content: Optional[str] = None,
    expected_updated_at: Optional[datetime] = None,
) -> dict[str, Any]:
    """Edit a sync block; every host shows the new text on next resolve.

    Write rights are the source pad's (editor and up). The previous
    state is snapshotted into ``pad_versions`` first (reason
    ``sync-block``), and ``expected_updated_at`` gives the same
    optimistic-concurrency guard as document saves.
    """
    block = (await session.execute(
        select(PadStore).where(
            PadStore.id == block_id,
            PadStore.pad_type == SYNC_BLOCK_PAD_TYPE,
            PadStore.deleted_at.is_(None),
        )
    )).scalar_one_or_none()
    if block is None:
        raise ResourceNotFoundError("Sync block not found")
    if not await authorize(session, user_id, block, PadAction.WRITE):
        raise PermissionDeniedError("Not authorized to write this sync block")

    new_title = _clean_title(title) if title is not None else block.display_name
    old_data = block.data if isinstance(block.data, dict) else {}
    old_content = old_data.get("content") if isinstance(old_data.get("content"), str) else ""
    new_content = (
        _clean_content(content, block_id=block_id) if content is not None else old_content
    )
    if new_title == block.display_name and new_content == old_content:
        return _serialize(block, can_write=True, with_content=True)
    if expected_updated_at is not None and block.updated_at != expected_updated_at:
        raise ConflictError("The sync block was modified by another session")

    # History first: the pre-edit state stays restorable through the
    # existing versions endpoints (owner restore, reader list).
    await PadVersion.create(
        session,
        pad_id=block.id,
        data=dict(old_data),
        pad_type=SYNC_BLOCK_PAD_TYPE,
        reason="sync-block",
    )
    new_updated_at = datetime.now(timezone.utc)
    stmt = (
        update(PadStore)
        .where(
            PadStore.id == block_id,
            PadStore.pad_type == SYNC_BLOCK_PAD_TYPE,
            PadStore.deleted_at.is_(None),
        )
        .values(
            display_name=new_title,
            data=sync_block_data(new_content),
            updated_at=new_updated_at,
        )
    )
    if expected_updated_at is not None:
        stmt = stmt.where(PadStore.updated_at == expected_updated_at)
    result = await session.execute(stmt)
    if result.rowcount == 0:
        await session.rollback()
        raise ConflictError("The sync block was modified by another session")
    await session.commit()
    refreshed = (await session.execute(
        select(PadStore).where(PadStore.id == block_id)
    )).scalar_one()
    return _serialize(refreshed, can_write=True, with_content=True)
