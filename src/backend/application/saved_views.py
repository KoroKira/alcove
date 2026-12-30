"""Pinned saved views (#541): CRUD over named, reusable library filters.

A saved view is a name plus a filter combination the owner already had
open on the dashboard -- folder, pad type, tag(s), status,
verification, title search, sort, workspace scope. Reopening one never
replays stored results: the frontend takes the saved ``filters`` dict
and re-issues the exact same paginated ``GET /api/pad/index`` call any
other dashboard visit makes, so a view can never show more than the
owner's access covers *right now*, and pagination is never bypassed.

:func:`_clean_filters` is the allowlist: every key is one of the
``pad_router.list_pad_index`` query parameters, every value is
re-validated against the same vocabulary that endpoint itself accepts
(pad type, status, verification, sort, tags_match) or the same bound
(folder/tag/tags/title length, tag count). An unknown key or an
out-of-vocabulary value is rejected at write time -- never stored,
regardless of what a client sends. ``workspace_id`` is checked only
for shape (a UUID) here; whether it is a workspace the owner still
belongs to is re-checked live, every reopen, by the index endpoint
itself (``_workspace_scope``), exactly as for any other call -- a
view can go stale (workspace left) without ever leaking its existence.

Strictly owner-scoped throughout: every lookup filters on
``owner_id == principal.id``, so a stranger's request for someone
else's view gets the same 404 as a request for an id that does not
exist -- no distinction leaks which is true.
"""
from __future__ import annotations

from typing import Any, Optional
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from application.errors import ApplicationError, ResourceNotFoundError, ValidationError
from application.principal import Principal
from database.models.saved_view_model import SAVED_VIEW_MAX_PER_OWNER, SAVED_VIEW_NAME_MAX, SavedViewStore
from database.models.user_model import UserStore

PAD_TYPE_VALUES = {"canvas", "document", "kanban", "gantt", "latex", "database"}
STATUS_VALUES = {"saved", "empty", "ready"}
VERIFICATION_VALUES = {"verified", "expired", "needs_review"}
SORT_VALUES = {"updated", "created", "name", "type", "sidebar"}
TAGS_MATCH_VALUES = {"any", "all"}

MAX_FOLDER_CHARS = 80
MAX_TAG_CHARS = 50
MAX_TAGS = 20
MAX_TITLE_CHARS = 200

_ALLOWED_FILTER_KEYS = {
    "workspace_id", "folder", "pad_type", "tag", "tags", "tags_match",
    "status", "verification", "title_query", "title_exact", "sort",
}


class SavedViewCapReachedError(ApplicationError):
    code = "saved_view_cap_reached"
    status_code = 409


def _clean_filters(raw: Any) -> dict:
    """Strict allowlist: unknown keys and out-of-vocabulary values are
    rejected, never silently dropped or stored as-is."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValidationError("filters doit être un objet.")
    unknown = set(raw) - _ALLOWED_FILTER_KEYS
    if unknown:
        raise ValidationError(
            f"Clé(s) de filtre non reconnue(s) : {', '.join(sorted(unknown))}.")

    cleaned: dict = {}

    workspace_id = raw.get("workspace_id")
    if workspace_id is not None:
        try:
            cleaned["workspace_id"] = str(UUID(str(workspace_id)))
        except (ValueError, AttributeError, TypeError):
            raise ValidationError("workspace_id invalide.") from None

    folder = raw.get("folder")
    if folder is not None:
        folder = str(folder).strip()
        if folder:
            if folder != "__none" and len(folder) > MAX_FOLDER_CHARS:
                raise ValidationError(f"folder dépasse {MAX_FOLDER_CHARS} caractères.")
            cleaned["folder"] = folder

    pad_type = raw.get("pad_type")
    if pad_type is not None:
        if pad_type not in PAD_TYPE_VALUES:
            raise ValidationError("pad_type invalide.")
        cleaned["pad_type"] = pad_type

    tag = raw.get("tag")
    if tag is not None:
        tag = str(tag).strip().lstrip("#")[:MAX_TAG_CHARS]
        if tag:
            cleaned["tag"] = tag

    tags = raw.get("tags")
    if tags is not None:
        if not isinstance(tags, list) or len(tags) > MAX_TAGS:
            raise ValidationError(f"tags doit être une liste d'au plus {MAX_TAGS} entrées.")
        cleaned_tags = [
            str(item).strip().lstrip("#")[:MAX_TAG_CHARS]
            for item in tags if str(item).strip()
        ]
        if cleaned_tags:
            cleaned["tags"] = cleaned_tags

    tags_match = raw.get("tags_match")
    if tags_match is not None:
        if tags_match not in TAGS_MATCH_VALUES:
            raise ValidationError("tags_match doit être 'any' ou 'all'.")
        cleaned["tags_match"] = tags_match

    status = raw.get("status")
    if status is not None:
        if status not in STATUS_VALUES:
            raise ValidationError("status invalide.")
        cleaned["status"] = status

    verification = raw.get("verification")
    if verification is not None:
        if verification not in VERIFICATION_VALUES:
            raise ValidationError("verification invalide.")
        cleaned["verification"] = verification

    for key in ("title_query", "title_exact"):
        value = raw.get(key)
        if value is not None:
            value = str(value).strip()
            if len(value) > MAX_TITLE_CHARS:
                raise ValidationError(f"{key} dépasse {MAX_TITLE_CHARS} caractères.")
            if value:
                cleaned[key] = value

    sort = raw.get("sort")
    if sort is not None:
        if sort not in SORT_VALUES:
            raise ValidationError("sort invalide.")
        cleaned["sort"] = sort

    return cleaned


async def _owned_view(session: AsyncSession, owner_id: UUID, view_id: UUID) -> SavedViewStore:
    row = (await session.execute(
        select(SavedViewStore).where(
            SavedViewStore.id == view_id, SavedViewStore.owner_id == owner_id,
        )
    )).scalar_one_or_none()
    if row is None:
        raise ResourceNotFoundError("Vue introuvable.")
    return row


def _serialize_view(row: SavedViewStore) -> dict:
    return {
        "id": str(row.id),
        "name": row.name,
        "filters": dict(row.filters or {}),
        "pinned": bool(row.pinned),
        "position": row.position,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def list_views(session: AsyncSession, principal: Principal) -> list[dict]:
    rows = (await session.execute(
        select(SavedViewStore)
        .where(SavedViewStore.owner_id == principal.id)
        .order_by(SavedViewStore.position.asc(), SavedViewStore.created_at.asc())
        .limit(SAVED_VIEW_MAX_PER_OWNER)
    )).scalars().all()
    return [_serialize_view(row) for row in rows]


def _clean_name(name: str) -> str:
    name = (name or "").strip()
    if not name or len(name) > SAVED_VIEW_NAME_MAX:
        raise ValidationError(f"name doit être non vide (max {SAVED_VIEW_NAME_MAX} caractères).")
    return name


async def create_view(
    session: AsyncSession, principal: Principal, *,
    name: str, filters: Optional[dict] = None, pinned: bool = True,
) -> dict:
    clean_name = _clean_name(name)
    cleaned_filters = _clean_filters(filters)

    # Serialise the cap check per owner (mirrors application.source_feeds):
    # lock the owner row so two concurrent creations cannot both pass the
    # count check and land at SAVED_VIEW_MAX_PER_OWNER + 1.
    owner = (await session.execute(
        select(UserStore.id).where(UserStore.id == principal.id).with_for_update()
    )).scalar_one_or_none()
    if owner is None:
        raise ResourceNotFoundError("Compte introuvable.")
    count = (await session.execute(
        select(func.count()).select_from(SavedViewStore)
        .where(SavedViewStore.owner_id == principal.id)
    )).scalar_one()
    if count >= SAVED_VIEW_MAX_PER_OWNER:
        raise SavedViewCapReachedError(
            f"Limite de {SAVED_VIEW_MAX_PER_OWNER} vues atteinte : supprimez-en une d'abord.")
    next_position = (await session.execute(
        select(func.coalesce(func.max(SavedViewStore.position), -1))
        .where(SavedViewStore.owner_id == principal.id)
    )).scalar_one() + 1

    row = SavedViewStore(
        id=uuid4(), owner_id=principal.id, name=clean_name, filters=cleaned_filters,
        pinned=bool(pinned), position=next_position,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _serialize_view(row)


async def update_view(
    session: AsyncSession, principal: Principal, view_id: UUID, *,
    name: Optional[str] = None, filters: Optional[dict] = None, pinned: Optional[bool] = None,
) -> dict:
    row = await _owned_view(session, principal.id, view_id)
    if name is not None:
        row.name = _clean_name(name)
    if filters is not None:
        row.filters = _clean_filters(filters)
    if pinned is not None:
        row.pinned = bool(pinned)
    await session.commit()
    await session.refresh(row)
    return _serialize_view(row)


async def delete_view(session: AsyncSession, principal: Principal, view_id: UUID) -> None:
    row = await _owned_view(session, principal.id, view_id)
    await session.delete(row)
    await session.commit()
