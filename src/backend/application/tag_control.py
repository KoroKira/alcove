"""Tag control (#491): browse/merge tags, pin favorites, auto-tag rules.

A dedicated module, deliberately separate from ``application.pads``
(read) and ``application.pad_writes`` (single-pad write): every write
this module performs still goes through
:class:`~application.pad_writes.PadWriteService`, so authorization,
optimistic concurrency, audit and reindexing stay exactly as they are
for any other metadata write -- this module only decides *which* pads
and *which* tags, never how a single pad's tags get written.

Three independent pieces:

- :func:`list_tags` / :func:`set_tag_favorite` -- the user's own tags
  with counts (aggregated in SQL, paginated, bounded), favorites
  persisted per user.
- :func:`preview_merge` / :func:`apply_merge` / :func:`undo_merge` --
  move every pad tagged ``source_tag`` to ``target_tag`` instead
  (merge when ``target_tag`` already exists elsewhere, rename
  otherwise -- the mechanics are identical). Preview never writes.
  Apply snapshots the previous tags of every pad it touches into a
  bounded report *before* writing, is idempotent when replayed with
  the same idempotency key, and never touches more than
  :data:`MAX_APPLY_PADS` pads in one call -- a second call with the
  same tags simply continues, since only pads still carrying
  ``source_tag`` match. Undo restores a reported pad's original tags
  only if they have not changed since (exact match on ``new_tags``);
  a pad that moved on is reported as an undo conflict, never
  silently overwritten.
- rule CRUD (:func:`list_rules`, :func:`create_rule`,
  :func:`update_rule`, :func:`delete_rule`) plus
  :func:`rules_for_creation_tags`, the single hook
  ``application.pad_writes.PadWriteService.create_pad`` calls at
  creation time. Rules are never replayed over the existing library:
  only explicit user rules, only at creation, so a pad's tags never
  change on their own after the fact.
"""

from __future__ import annotations

import logging
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from application.errors import (
    ApplicationError,
    ConflictError,
    PermissionDeniedError,
    ResourceNotFoundError,
    ValidationError,
)
from application.idempotency import reserve
from application.principal import Principal
from database.models import PadStore
from database.models.tag_control_model import (
    MAX_FAVORITES_PER_USER,
    MAX_REPORT_ITEMS,
    MAX_RULES_PER_USER,
    TAG_MAX_LENGTH,
    TagFavoriteStore,
    TagMergeOperationStore,
    TagRuleStore,
)

logger = logging.getLogger(__name__)

MAX_TAGS_PER_PAD = 20
MAX_LIST_LIMIT = 200
DEFAULT_LIST_LIMIT = 50
MAX_APPLY_PADS = 500
MAX_PREVIEW_SAMPLE = 20
RESERVED_TAG = "read-later"
_MATCH_TYPES = frozenset({"tag", "folder", "source_type"})


def _clean_tag(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lstrip("#")[:TAG_MAX_LENGTH]
    return cleaned or None


def _validate_tag_name(raw: Any, *, field: str) -> str:
    cleaned = _clean_tag(raw)
    if not cleaned:
        raise ValidationError(f"{field} must be a non-empty string of at most {TAG_MAX_LENGTH} characters")
    if cleaned == RESERVED_TAG:
        raise ValidationError(f"'{RESERVED_TAG}' is reserved and cannot be used as {field}")
    return cleaned


def _dedupe_tags(tags: list[str]) -> list[str]:
    seen: list[str] = []
    for tag in tags:
        if tag not in seen:
            seen.append(tag)
    return seen[:MAX_TAGS_PER_PAD]


# ── Tags with counts + favorites ────────────────────────────────────────

async def list_tags(
    session: AsyncSession,
    principal: Principal,
    *,
    workspace_id: Optional[UUID] = None,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> dict:
    """The caller's own tags with pad counts, paginated and bounded.

    Aggregated entirely in SQL over the exact readable boundary
    (same scoping as ``application.pads.PadQueryService``): a
    stranger or a non-owner never sees another user's tags or
    counts. Pinned favorites sort first, then by count, then
    alphabetically; the payload is always ``limit`` rows or fewer,
    never the whole library.
    """
    from application.pads import PadQueryService

    limit = max(1, min(int(limit), MAX_LIST_LIMIT))
    offset = max(0, int(offset))

    conditions = [
        PadStore.deleted_at.is_(None),
        PadQueryService.readable_filter(principal.id, workspace_id, include_public=False),
    ]
    if workspace_id is not None:
        conditions.append(PadStore.workspace_id == workspace_id)

    base = select(PadStore.tags).where(*conditions).subquery()
    tag_value = func.unnest(base.c.tags).label("tag")
    grouped = (
        select(tag_value, func.count().label("count"))
        .select_from(base)
        .group_by("tag")
        .subquery()
    )

    total = (await session.execute(
        select(func.count()).select_from(grouped)
    )).scalar() or 0

    favorites = set((await session.execute(
        select(TagFavoriteStore.tag).where(TagFavoriteStore.user_id == principal.id)
    )).scalars().all())

    order = [grouped.c.count.desc(), func.lower(grouped.c.tag).asc()]
    if favorites:
        from sqlalchemy import case
        order.insert(0, case((grouped.c.tag.in_(favorites), 0), else_=1).asc())

    rows = (await session.execute(
        select(grouped.c.tag, grouped.c.count)
        .order_by(*order)
        .limit(limit)
        .offset(offset)
    )).all()

    return {
        "tags": [
            {"tag": row.tag, "count": int(row.count), "pinned": row.tag in favorites}
            for row in rows
        ],
        "total": int(total),
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(rows) < total,
    }


async def set_tag_favorite(
    session: AsyncSession, principal: Principal, tag: str, pinned: bool
) -> dict:
    cleaned = _validate_tag_name(tag, field="tag")
    existing = (await session.execute(
        select(TagFavoriteStore).where(
            TagFavoriteStore.user_id == principal.id,
            TagFavoriteStore.tag == cleaned,
        )
    )).scalar_one_or_none()
    if pinned:
        if existing is None:
            count = (await session.execute(
                select(func.count()).where(TagFavoriteStore.user_id == principal.id)
            )).scalar() or 0
            if count >= MAX_FAVORITES_PER_USER:
                raise ValidationError(
                    f"At most {MAX_FAVORITES_PER_USER} favorite tags are kept; unpin one first"
                )
            session.add(TagFavoriteStore(user_id=principal.id, tag=cleaned, position=count))
    elif existing is not None:
        await session.delete(existing)
    await session.commit()
    return {"tag": cleaned, "pinned": pinned}


# ── Merge / move preview + apply + undo ─────────────────────────────────

def _tag_summary_row_to_dict(row) -> dict:
    return {"id": str(row.id), "display_name": row.display_name, "tags": list(row.tags or [])}


async def preview_merge(
    session: AsyncSession,
    principal: Principal,
    *,
    source_tag: str,
    target_tag: str,
    workspace_id: Optional[UUID] = None,
) -> dict:
    """Bounded counts + a sample of what a merge/move would change. No writes."""
    from application.pads import PadQueryService

    source = _validate_tag_name(source_tag, field="source_tag")
    target = _validate_tag_name(target_tag, field="target_tag")
    if source == target:
        raise ValidationError("source_tag and target_tag must differ")

    conditions = [
        PadStore.deleted_at.is_(None),
        PadQueryService.readable_filter(principal.id, workspace_id, include_public=False),
    ]
    if workspace_id is not None:
        conditions.append(PadStore.workspace_id == workspace_id)

    base = select(PadStore.id, PadStore.display_name, PadStore.tags).where(*conditions).subquery()

    counts = (await session.execute(
        select(
            func.count().filter(base.c.tags.any(source)).label("source_count"),
            func.count().filter(base.c.tags.any(target)).label("target_count"),
            func.count().filter(
                base.c.tags.any(source) & base.c.tags.any(target)
            ).label("overlap_count"),
        ).select_from(base)
    )).one()

    sample_rows = (await session.execute(
        select(base.c.id, base.c.display_name, base.c.tags)
        .where(base.c.tags.any(source))
        .order_by(base.c.display_name.asc())
        .limit(MAX_PREVIEW_SAMPLE)
    )).all()

    source_count = int(counts.source_count)
    target_count = int(counts.target_count)
    overlap_count = int(counts.overlap_count)
    return {
        "source_tag": source,
        "target_tag": target,
        "source_count": source_count,
        "target_count": target_count,
        "overlap_count": overlap_count,
        "changed_count": source_count,
        "resulting_count": source_count + target_count - overlap_count,
        "sample": [_tag_summary_row_to_dict(row) for row in sample_rows],
        "sample_truncated": source_count > len(sample_rows),
        "will_be_capped": source_count > MAX_APPLY_PADS,
        "apply_cap": MAX_APPLY_PADS,
    }


def _new_tags_after_merge(current: list[str], source: str, target: str) -> list[str]:
    without_source = [t for t in current if t != source]
    if target not in without_source:
        without_source.append(target)
    return _dedupe_tags(without_source)


async def apply_merge(
    session: AsyncSession,
    principal: Principal,
    *,
    source_tag: str,
    target_tag: str,
    reason: Optional[str] = None,
    workspace_id: Optional[UUID] = None,
    idempotency_key: Optional[str] = None,
) -> dict:
    """Move every pad tagged ``source_tag`` to ``target_tag`` instead.

    At most :data:`MAX_APPLY_PADS` pads per call -- a further call
    with the same tags continues where this one left off, since the
    match condition is "still carries source_tag". Each pad's write
    goes through ``PadWriteService.update_metadata`` (same
    authorization/concurrency/audit as any other tag edit); a pad the
    caller can read but not write, or one that was concurrently
    edited, is reported as refused/conflicted rather than failing the
    whole call. The full per-pad before/after is persisted (bounded
    to :data:`MAX_REPORT_ITEMS`) so :func:`undo_merge` can restore it
    later.
    """
    from application.pad_writes import PadWriteService
    from application.pads import PadQueryService

    source = _validate_tag_name(source_tag, field="source_tag")
    target = _validate_tag_name(target_tag, field="target_tag")
    if source == target:
        raise ValidationError("source_tag and target_tag must differ")
    reason = (str(reason)[:500] if reason else None)

    payload = {
        "source_tag": source, "target_tag": target, "reason": reason,
        "workspace_id": str(workspace_id) if workspace_id else None,
    }
    record, replay = await reserve(
        session, principal_id=principal.id, scope="session",
        operation="tag_control.merge_apply", key=idempotency_key, payload=payload,
    )
    if replay is not None:
        return replay
    if record is not None:
        # Committed now, before any per-item rollback below: an item's
        # conflict/refusal must never wipe out this reservation along
        # with it (each per-pad write below commits or rolls back on
        # its own, same isolation as application.pad_batch).
        await session.commit()

    conditions = [
        PadStore.deleted_at.is_(None),
        PadQueryService.readable_filter(principal.id, workspace_id, include_public=False),
        PadStore.tags.any(source),
    ]
    if workspace_id is not None:
        conditions.append(PadStore.workspace_id == workspace_id)

    total_matched = (await session.execute(
        select(func.count()).where(*conditions)
    )).scalar() or 0

    candidates = (await session.execute(
        select(PadStore.id, PadStore.display_name, PadStore.tags, PadStore.updated_at)
        .where(*conditions)
        .order_by(PadStore.updated_at.asc())
        .limit(MAX_APPLY_PADS)
    )).all()

    service = PadWriteService(session)
    items: list[dict] = []
    applied_count = 0
    for row in candidates:
        new_tags = _new_tags_after_merge(list(row.tags or []), source, target)
        item: dict[str, Any] = {
            "pad_id": str(row.id),
            "display_name": row.display_name,
            "previous_tags": list(row.tags or []),
            "new_tags": new_tags,
        }
        try:
            await service.update_metadata(
                principal, row.id, {"tags": new_tags}, row.updated_at,
                reason_detail=f"tag_control_merge:{source}->{target}" + (f" ({reason})" if reason else ""),
            )
            item["status"] = "applied"
            item["undo_status"] = None
            applied_count += 1
        except (ResourceNotFoundError, PermissionDeniedError):
            await session.rollback()
            item["status"] = "refused"
            item["undo_status"] = None
        except ConflictError as exc:
            await session.rollback()
            item["status"] = "conflict"
            item["undo_status"] = None
            item["message"] = exc.message
        except ApplicationError as exc:
            await session.rollback()
            item["status"] = "refused"
            item["undo_status"] = None
            item["message"] = exc.message
        items.append(item)

    operation = TagMergeOperationStore(
        owner_id=principal.id,
        source_tag=source,
        target_tag=target,
        reason=reason,
        total_matched=int(total_matched),
        processed_count=len(candidates),
        applied_count=applied_count,
        capped=int(total_matched) > MAX_APPLY_PADS,
        items=items[:MAX_REPORT_ITEMS],
    )
    session.add(operation)
    await session.flush()
    response = operation.to_dict()
    await session.commit()
    if record is not None:
        from application.idempotency import complete

        await complete(session, record.id, response, resource_id=operation.id)
    return response


async def _owned_operation(
    session: AsyncSession, principal: Principal, operation_id: UUID
) -> TagMergeOperationStore:
    operation = (await session.execute(
        select(TagMergeOperationStore).where(
            TagMergeOperationStore.id == operation_id,
            TagMergeOperationStore.owner_id == principal.id,
        )
    )).scalar_one_or_none()
    if operation is None:
        raise ResourceNotFoundError("Tag merge operation not found")
    return operation


async def get_operation(
    session: AsyncSession, principal: Principal, operation_id: UUID
) -> dict:
    operation = await _owned_operation(session, principal, operation_id)
    return operation.to_dict()


async def list_operations(
    session: AsyncSession, principal: Principal, *, limit: int = 20
) -> list[dict]:
    limit = max(1, min(int(limit), 100))
    rows = (await session.execute(
        select(TagMergeOperationStore)
        .where(TagMergeOperationStore.owner_id == principal.id)
        .order_by(TagMergeOperationStore.applied_at.desc())
        .limit(limit)
    )).scalars().all()
    return [row.to_dict(include_items=False) for row in rows]


async def undo_merge(
    session: AsyncSession,
    principal: Principal,
    operation_id: UUID,
    *,
    idempotency_key: Optional[str] = None,
) -> dict:
    """Restore a merge's pads to their pre-merge tags, item by item.

    Only items whose tags still equal the merge's ``new_tags`` exactly
    are restored; a pad that changed since (another edit, a second
    merge, a manual re-tag) is reported as an undo conflict rather
    than silently overwritten. Safe to call again: already-restored
    or already-conflicted items are left alone.
    """
    from application.pad_writes import PadWriteService

    # Ownership is checked before any reservation is made: a bad
    # operation_id must never leave a dangling in-progress reservation
    # behind for the caller's idempotency key.
    operation = await _owned_operation(session, principal, operation_id)

    payload = {"operation_id": str(operation_id)}
    record, replay = await reserve(
        session, principal_id=principal.id, scope="session",
        operation="tag_control.merge_undo", key=idempotency_key, payload=payload,
    )
    if replay is not None:
        return replay
    if record is not None:
        await session.commit()

    service = PadWriteService(session)
    items = [dict(item) for item in (operation.items or [])]
    # Captured once: a later item's rollback expires ORM attributes on
    # this shared session (same as application.pad_batch), and the
    # operation row's own id/tags are only used to label the writes.
    undo_label = f"tag_control_undo:{operation.source_tag}->{operation.target_tag}"

    for item in items:
        if item.get("status") != "applied" or item.get("undo_status") is not None:
            continue
        pad_id = UUID(item["pad_id"])
        current = (await session.execute(
            select(PadStore.tags, PadStore.updated_at).where(PadStore.id == pad_id)
        )).first()
        if current is None:
            item["undo_status"] = "conflict"
            item["undo_message"] = "Pad no longer exists"
            continue
        if list(current.tags or []) != item["new_tags"]:
            item["undo_status"] = "conflict"
            item["undo_message"] = "Pad tags changed since the merge; not overwritten"
            continue
        try:
            await service.update_metadata(
                principal, pad_id, {"tags": item["previous_tags"]}, current.updated_at,
                reason_detail=undo_label,
            )
            item["undo_status"] = "restored"
        except (ResourceNotFoundError, PermissionDeniedError):
            await session.rollback()
            item["undo_status"] = "conflict"
            item["undo_message"] = "Pad not found or access denied"
        except ConflictError as exc:
            await session.rollback()
            item["undo_status"] = "conflict"
            item["undo_message"] = exc.message
        except ApplicationError as exc:
            await session.rollback()
            item["undo_status"] = "conflict"
            item["undo_message"] = exc.message

    operation.items = items
    if operation.undone_at is None:
        from datetime import datetime, timezone
        operation.undone_at = datetime.now(timezone.utc)
    await session.flush()
    response = operation.to_dict()
    await session.commit()
    if record is not None:
        from application.idempotency import complete

        await complete(session, record.id, response, resource_id=operation.id)
    return response


# ── Rules CRUD (creation-time only, never replayed) ─────────────────────

async def list_rules(session: AsyncSession, principal: Principal) -> list[dict]:
    rows = (await session.execute(
        select(TagRuleStore)
        .where(TagRuleStore.owner_id == principal.id)
        .order_by(TagRuleStore.created_at.asc())
    )).scalars().all()
    return [row.to_dict() for row in rows]


async def create_rule(
    session: AsyncSession,
    principal: Principal,
    *,
    match_type: str,
    match_value: str,
    add_tag: str,
    enabled: bool = True,
) -> dict:
    if match_type not in _MATCH_TYPES:
        raise ValidationError(f"match_type must be one of {sorted(_MATCH_TYPES)}")
    value = (match_value or "").strip()[:80]
    if not value:
        raise ValidationError("match_value must be a non-empty string")
    tag = _validate_tag_name(add_tag, field="add_tag")

    count = (await session.execute(
        select(func.count()).where(TagRuleStore.owner_id == principal.id)
    )).scalar() or 0
    if count >= MAX_RULES_PER_USER:
        raise ValidationError(f"At most {MAX_RULES_PER_USER} rules are kept per user")

    rule = TagRuleStore(
        owner_id=principal.id, match_type=match_type, match_value=value,
        add_tag=tag, enabled=bool(enabled),
    )
    session.add(rule)
    await session.commit()
    return rule.to_dict()


async def update_rule(
    session: AsyncSession,
    principal: Principal,
    rule_id: UUID,
    changes: dict,
) -> dict:
    rule = (await session.execute(
        select(TagRuleStore).where(
            TagRuleStore.id == rule_id, TagRuleStore.owner_id == principal.id
        )
    )).scalar_one_or_none()
    if rule is None:
        raise ResourceNotFoundError("Tag rule not found")
    if "match_type" in changes:
        if changes["match_type"] not in _MATCH_TYPES:
            raise ValidationError(f"match_type must be one of {sorted(_MATCH_TYPES)}")
        rule.match_type = changes["match_type"]
    if "match_value" in changes:
        value = (changes["match_value"] or "").strip()[:80]
        if not value:
            raise ValidationError("match_value must be a non-empty string")
        rule.match_value = value
    if "add_tag" in changes:
        rule.add_tag = _validate_tag_name(changes["add_tag"], field="add_tag")
    if "enabled" in changes:
        rule.enabled = bool(changes["enabled"])
    await session.commit()
    # updated_at is DB-computed (onupdate=func.now()); it is left expired
    # after the UPDATE flush, and to_dict() must never touch an expired
    # attribute outside an awaited call (MissingGreenlet).
    await session.refresh(rule)
    return rule.to_dict()


async def delete_rule(session: AsyncSession, principal: Principal, rule_id: UUID) -> None:
    rule = (await session.execute(
        select(TagRuleStore).where(
            TagRuleStore.id == rule_id, TagRuleStore.owner_id == principal.id
        )
    )).scalar_one_or_none()
    if rule is None:
        raise ResourceNotFoundError("Tag rule not found")
    await session.delete(rule)
    await session.commit()


async def rules_for_creation_tags(
    session: AsyncSession,
    owner_id: UUID,
    *,
    tags: list[str],
    folder: Optional[str] = None,
    source_type: Optional[str] = None,
) -> list[str]:
    """Explicit rule matches for a pad being created -- never for an edit.

    Called once, from ``PadWriteService.create_pad``, with the tags/
    folder/source already resolved for the new pad. Returns only the
    *additional* tags to add (deduped, bounded); the caller merges
    them with its own tags and keeps the existing 20-tag cap.
    """
    rules = (await session.execute(
        select(TagRuleStore).where(
            TagRuleStore.owner_id == owner_id, TagRuleStore.enabled.is_(True)
        ).limit(MAX_RULES_PER_USER)
    )).scalars().all()
    if not rules:
        return []
    added: list[str] = []
    for rule in rules:
        matched = (
            (rule.match_type == "tag" and rule.match_value in tags)
            or (rule.match_type == "folder" and folder is not None and rule.match_value == folder)
            or (rule.match_type == "source_type" and source_type is not None and rule.match_value == source_type)
        )
        if matched and rule.add_tag not in tags and rule.add_tag not in added:
            added.append(rule.add_tag)
    return added
