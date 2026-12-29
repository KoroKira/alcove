"""Bounded batch pad operations (issue #459).

A single call runs up to :data:`MAX_BATCH_ITEMS` independent pad writes
(replace / archive / rename / organize) through the existing
:class:`~application.pad_writes.PadWriteService` methods, one item at a
time. Each item commits or rolls back on its own -- a conflict or a
refused item never undoes an earlier item's successful write, and the
batch is never silently all-or-nothing. Only two checks run *before*
any item executes and can refuse the whole call: too many items, and
the combined content/data size across all items.

Permission/not-found refusals are deliberately collapsed into one
generic ``not_found_or_denied`` code with an identical message, so a
batch caller can never distinguish "this pad does not exist" from
"you may read it but not write it" from "you may not even read it" --
the same indistinguishability the single-pad tools already apply to
archive and to a stranger probing a private pad.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import select as sa_select
from sqlalchemy.ext.asyncio import AsyncSession

from application.errors import (
    ApplicationError,
    ConflictError,
    PermissionDeniedError,
    ResourceNotFoundError,
    ValidationError,
)
from application.pad_writes import PadWriteService
from application.pads import PadQueryService
from application.principal import Principal
from database.models import PadStore

logger = logging.getLogger(__name__)

MAX_BATCH_ITEMS = 100
# Combined size of every item's content/data payload, serialized, in
# bytes. Checked once up front -- a batch that would exceed it writes
# nothing, rather than succeeding partway through.
MAX_BATCH_CONTENT_BYTES = 8_000_000
MAX_BATCH_TAGS = 20

_VALID_OPS = frozenset({"replace", "archive", "rename", "organize"})
_ALLOWED_FIELDS: dict[str, frozenset[str]] = {
    "replace": frozenset({"content", "data"}),
    "archive": frozenset(),
    "rename": frozenset({"display_name"}),
    "organize": frozenset(
        {"display_name", "folder", "add_tags", "tags", "workspace_id"}
    ),
}
_CORE_FIELDS = frozenset({"op", "pad_id", "expected_updated_at", "reason"})


def _item_content_bytes(item: dict) -> int:
    total = 0
    content = item.get("content")
    if isinstance(content, str):
        total += len(content.encode("utf-8"))
    data = item.get("data")
    if data is not None:
        try:
            total += len(json.dumps(data, ensure_ascii=False).encode("utf-8"))
        except TypeError:
            pass
    return total


async def _readable_pad_row(
    session: AsyncSession, principal: Principal, pad_id: UUID, *columns
):
    """One pad's columns, only if ``principal`` may at least read it.

    Used solely to merge a partial write (new content into existing
    data, new tags into existing tags) -- never to decide whether the
    write itself is allowed; ``PadWriteService`` still enforces that
    and a denial there is folded into the same generic refusal.
    """
    return (
        await session.execute(
            sa_select(*columns).where(
                PadStore.id == pad_id,
                PadQueryService.readable_filter(principal.id, principal.workspace_id),
            )
        )
    ).first()


async def _run_item(
    service: PadWriteService,
    principal: Principal,
    index: int,
    item: Any,
    seen_pad_ids: set[str],
    *,
    reason: Optional[str],
    idempotency_key: Optional[str],
    source: str,
) -> dict[str, Any]:
    if not isinstance(item, dict):
        return {
            "index": index, "pad_id": None, "op": None, "status": "refused",
            "code": "validation", "message": "each batch item must be an object",
        }
    op = item.get("op")
    raw_pad_id = item.get("pad_id")
    try:
        pad_id = UUID(str(raw_pad_id))
    except (ValueError, TypeError, AttributeError):
        return {
            "index": index,
            "pad_id": str(raw_pad_id) if raw_pad_id is not None else None,
            "op": op, "status": "refused", "code": "validation",
            "message": "pad_id must be a UUID",
        }
    pad_key = str(pad_id)

    def refused(code: str, message: str) -> dict[str, Any]:
        return {"index": index, "pad_id": pad_key, "op": op,
                "status": "refused", "code": code, "message": message}

    # Duplicates are checked before anything else: the first occurrence
    # of a pad_id always runs, every later one is refused outright.
    if pad_key in seen_pad_ids:
        return refused("duplicate_pad",
                        "pad_id already appears earlier in this batch")
    seen_pad_ids.add(pad_key)

    if op not in _VALID_OPS:
        return refused("validation",
                        "op must be one of replace, archive, rename, organize")

    raw_expected = item.get("expected_updated_at")
    try:
        expected = datetime.fromisoformat(str(raw_expected))
    except (ValueError, TypeError):
        return refused("validation",
                        "expected_updated_at must be an ISO 8601 timestamp")
    if expected.tzinfo is None:
        return refused("validation",
                        "expected_updated_at must include a timezone")

    extra_keys = set(item) - _CORE_FIELDS
    unknown = extra_keys - _ALLOWED_FIELDS[op]
    if unknown:
        return refused(
            "validation",
            f"fields not valid for op '{op}': {sorted(unknown)}",
        )

    raw_reason = item.get("reason")
    item_reason = raw_reason if raw_reason is not None else reason
    src_prefix = "mcp" if source == "mcp" else "api"
    item_key = (
        hashlib.sha256(f"{idempotency_key}:{index}".encode("utf-8")).hexdigest()
        if idempotency_key else None
    )

    try:
        if op == "replace":
            has_content = "content" in item and item["content"] is not None
            has_data = "data" in item and item["data"] is not None
            if has_content == has_data:
                return refused(
                    "validation",
                    "replace requires exactly one of content or data")
            if has_content:
                if not isinstance(item["content"], str) or not item["content"].strip():
                    return refused("validation",
                                    "content must be a non-empty string")
                row = await _readable_pad_row(
                    service.session, principal, pad_id,
                    PadStore.data, PadStore.pad_type)
                if row is None:
                    return refused("not_found_or_denied",
                                    "Pad not found or access denied.")
                if (row.pad_type or "canvas") != "document":
                    return refused(
                        "validation",
                        "content replace requires a document pad; "
                        "use data for a structured pad")
                merged = dict(row.data) if isinstance(row.data, dict) else {}
                merged["content"] = item["content"]
                merged.setdefault("format", "markdown")
                data_to_write: dict[str, Any] = merged
            else:
                if not isinstance(item["data"], dict):
                    return refused("validation", "data must be an object")
                data_to_write = item["data"]
            response, replayed = await service.update_data(
                principal, pad_id, data_to_write, expected, item_key,
                version_reason=f"{src_prefix}_batch_replace",
                reason_detail=item_reason,
            )
        elif op == "archive":
            response, replayed = await service.archive_pad(
                principal, pad_id, expected,
                reason_detail=item_reason, idempotency_key=item_key)
        elif op == "rename":
            name = item.get("display_name")
            if not isinstance(name, str) or not name.strip():
                return refused("validation",
                                "display_name is required for rename")
            response, replayed = await service.update_metadata(
                principal, pad_id, {"display_name": name}, expected,
                item_key, reason_detail=item_reason)
        else:  # organize
            changes: dict[str, Any] = {}
            for field in ("display_name", "folder", "workspace_id"):
                if field in item:
                    changes[field] = item[field]
            if "tags" in item or "add_tags" in item:
                if "tags" in item:
                    raw_tags = item["tags"]
                    if not isinstance(raw_tags, list):
                        return refused("validation", "tags must be a list")
                    base = [str(t).strip()[:50] for t in raw_tags if str(t).strip()]
                else:
                    row = await _readable_pad_row(
                        service.session, principal, pad_id, PadStore.tags)
                    if row is None:
                        return refused("not_found_or_denied",
                                        "Pad not found or access denied.")
                    base = list(row.tags or [])
                if item.get("add_tags"):
                    if not isinstance(item["add_tags"], list):
                        return refused("validation", "add_tags must be a list")
                    for tag in item["add_tags"]:
                        cleaned = str(tag).strip()[:50]
                        if cleaned and cleaned not in base:
                            base.append(cleaned)
                if len(base) > MAX_BATCH_TAGS:
                    return refused(
                        "validation",
                        f"a pad keeps at most {MAX_BATCH_TAGS} tags; "
                        "this would exceed it")
                changes["tags"] = base
            if not changes:
                return refused(
                    "validation",
                    "organize requires at least one of display_name, "
                    "folder, add_tags, tags, workspace_id")
            response, replayed = await service.update_metadata(
                principal, pad_id, changes, expected, item_key,
                reason_detail=item_reason)
    except (ResourceNotFoundError, PermissionDeniedError):
        # Roll back this item alone: a failed item may have flushed an
        # idempotency reservation (or a snapshot) that the next item's
        # commit must never persist as an orphan.
        await service.session.rollback()
        return refused("not_found_or_denied", "Pad not found or access denied.")
    except ConflictError as exc:
        await service.session.rollback()
        return {
            "index": index, "pad_id": pad_key, "op": op, "status": "conflict",
            "code": "conflict", "message": exc.message,
            "server_updated_at": (exc.details or {}).get("server_updated_at"),
        }
    except ValidationError as exc:
        await service.session.rollback()
        return refused("validation", exc.message)
    except ApplicationError as exc:
        await service.session.rollback()
        return refused(exc.code, exc.message)
    except Exception:
        await service.session.rollback()
        logger.exception("batch item %s (%s) failed", index, op)
        return refused("internal_error", "This item failed; no write was applied for it.")

    return {
        "index": index, "pad_id": pad_key, "op": op, "status": "success",
        "updated_at": response.get("updated_at"),
        "previous_version_id": response.get("previous_version_id"),
        "replayed": bool(replayed),
    }


async def batch_pads(
    session: AsyncSession,
    principal: Principal,
    operations: list[Any],
    *,
    reason: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    source: str = "api",
) -> dict[str, Any]:
    """Run up to :data:`MAX_BATCH_ITEMS` independent pad writes.

    Each item is one of ``replace`` (content or data), ``archive``,
    ``rename`` (display_name) or ``organize`` (display_name / folder /
    add_tags / tags / workspace_id), identified by ``pad_id`` and
    guarded by its own ``expected_updated_at``. Every item commits or
    is refused on its own through ``PadWriteService`` -- a failure
    never rolls back an earlier item's write. ``source`` is ``"api"``
    or ``"mcp"``, used only to tag replace's protected version reason
    (``api_batch_replace`` / ``mcp_batch_replace``).
    """
    if not isinstance(operations, list) or not 1 <= len(operations) <= MAX_BATCH_ITEMS:
        raise ValidationError(
            f"operations must contain between 1 and {MAX_BATCH_ITEMS} items")

    total_bytes = sum(
        _item_content_bytes(item) for item in operations if isinstance(item, dict)
    )
    if total_bytes > MAX_BATCH_CONTENT_BYTES:
        raise ValidationError(
            "Combined content/data of this batch exceeds "
            f"{MAX_BATCH_CONTENT_BYTES} bytes")

    service = PadWriteService(session)
    seen_pad_ids: set[str] = set()
    results = [
        await _run_item(
            service, principal, index, item, seen_pad_ids,
            reason=reason, idempotency_key=idempotency_key, source=source,
        )
        for index, item in enumerate(operations)
    ]
    summary = {
        "total": len(results),
        "succeeded": sum(1 for r in results if r["status"] == "success"),
        "conflicts": sum(1 for r in results if r["status"] == "conflict"),
        "refused": sum(1 for r in results if r["status"] == "refused"),
    }
    return {"results": results, "summary": summary}
