"""Per-folder concept-graph opt-in, hides, and explainable passages (#498).

Owner-only in this lot, by construction: every function here takes
the caller's own ``owner_id`` and every query is additionally filtered
by it, so there is no path to another user's folder, setting, concept
or passage, whatever workspace or sharing grant exists on the pads
themselves (contrast the whole-library graph, which deliberately
counts another owner's *public* pads -- see ``test_graph_themes.py``;
a folder is a personal namespace, so this layer does not).
"""

from __future__ import annotations

from typing import List, Optional
from uuid import UUID

from sqlalchemy import delete as sa_delete, select as sa_select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from application.errors import ValidationError
from application.trash_folders import normalize_folder_name
from database.models.folder_concept_model import (
    FOLDER_CONCEPT_NAME_MAX,
    GRAPH_CONCEPT_HIDE_MAX_PER_FOLDER,
    FolderConceptSettingStore,
    GraphConceptHideStore,
)

# A folder-scoped request never reads more pads than this, independent
# of folder size (#498 "coût borné"); past it the response says so
# rather than silently showing only the oldest ones.
FOLDER_CONCEPT_PAD_CAP = 2000
# Passages are computed on demand (reads a pad's own text), so they
# stay bounded per request regardless of how many pads a concept
# touches: at most this many member pads are scanned, at most this
# many excerpts kept per pad.
CONCEPT_PASSAGE_PAD_CAP = 8
CONCEPT_PASSAGES_PER_PAD = 2


def clean_folder_name(folder: str) -> str:
    """Same normalization/validation as folder create/rename (#63)."""
    return normalize_folder_name(folder)


def clean_concept_label(label: str) -> str:
    label = (label or "").strip().lower()
    if not label:
        raise ValidationError("Concept label is required")
    if len(label) > FOLDER_CONCEPT_NAME_MAX:
        raise ValidationError(
            f"Concept label must be at most {FOLDER_CONCEPT_NAME_MAX} characters"
        )
    return label


async def get_folder_concept_setting(
    session: AsyncSession, owner_id: UUID, folder: str
) -> dict:
    """``{folder, enabled}``; missing row = disabled (#498 default-off)."""
    name = clean_folder_name(folder)
    row = (await session.execute(
        sa_select(FolderConceptSettingStore.enabled).where(
            FolderConceptSettingStore.owner_id == owner_id,
            FolderConceptSettingStore.folder == name,
        )
    )).scalar_one_or_none()
    return {"folder": name, "enabled": bool(row)}


async def set_folder_concept_setting(
    session: AsyncSession, owner_id: UUID, folder: str, enabled: bool,
) -> dict:
    """Upsert the owner's opt-in flag for one folder.

    Toggling off is "propre" by construction: concepts are never
    stored, only computed from the current opt-in + the folder's live
    ``content_terms`` on every read, so there is nothing left behind
    to clean up and nothing stale to serve on the next read either way.
    """
    name = clean_folder_name(folder)
    stmt = pg_insert(FolderConceptSettingStore).values(
        owner_id=owner_id, folder=name, enabled=bool(enabled),
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[
            FolderConceptSettingStore.owner_id,
            FolderConceptSettingStore.folder,
        ],
        set_={"enabled": stmt.excluded.enabled},
    )
    await session.execute(stmt)
    await session.commit()
    return {"folder": name, "enabled": bool(enabled)}


async def list_hidden_concepts(
    session: AsyncSession, owner_id: UUID, folder: str,
) -> List[str]:
    name = clean_folder_name(folder)
    rows = (await session.execute(
        sa_select(GraphConceptHideStore.label).where(
            GraphConceptHideStore.owner_id == owner_id,
            GraphConceptHideStore.folder == name,
        ).order_by(GraphConceptHideStore.label)
    )).scalars().all()
    return list(rows)


async def set_concept_hidden(
    session: AsyncSession, owner_id: UUID, folder: str, label: str, hidden: bool,
) -> List[str]:
    """Hide/unhide one concept label for this folder; returns the full
    updated hidden list (bounded, see ``GRAPH_CONCEPT_HIDE_MAX_PER_FOLDER``)."""
    name = clean_folder_name(folder)
    clean_label = clean_concept_label(label)
    if hidden:
        existing = await list_hidden_concepts(session, owner_id, name)
        if clean_label not in existing and len(existing) >= GRAPH_CONCEPT_HIDE_MAX_PER_FOLDER:
            raise ValidationError(
                f"At most {GRAPH_CONCEPT_HIDE_MAX_PER_FOLDER} hidden concepts per folder"
            )
        stmt = pg_insert(GraphConceptHideStore).values(
            owner_id=owner_id, folder=name, label=clean_label,
        ).on_conflict_do_nothing()
        await session.execute(stmt)
    else:
        await session.execute(sa_delete(GraphConceptHideStore).where(
            GraphConceptHideStore.owner_id == owner_id,
            GraphConceptHideStore.folder == name,
            GraphConceptHideStore.label == clean_label,
        ))
    await session.commit()
    return await list_hidden_concepts(session, owner_id, name)


async def _concept_member_pads(
    session: AsyncSession, owner_id: UUID, folder: str, label: str,
) -> Optional[dict]:
    """``{count, pads}`` for one concept, or ``None`` if the folder's
    opt-in is off or the label is not a current concept. ``pads`` is
    capped at ``CONCEPT_PASSAGE_PAD_CAP`` rows (``id``, ``pad_type``,
    ``data``, ``display_name``); ``count`` is the concept's exact,
    uncapped member count, so truncation can be reported honestly."""
    from services.content_terms import aggregate_content_concepts

    from application.pads import PadQueryService

    name = clean_folder_name(folder)
    setting = await get_folder_concept_setting(session, owner_id, name)
    if not setting["enabled"]:
        return None
    clean_label = clean_concept_label(label)
    rows = await PadQueryService(session).list_owner_folder_graph_rows(
        owner_id, name, limit=FOLDER_CONCEPT_PAD_CAP + 1,
    )
    rows = rows[:FOLDER_CONCEPT_PAD_CAP]
    tag_labels = {
        str(tag).lstrip("#") for row in rows for tag in (row.get("tags") or [])
    }
    concepts = aggregate_content_concepts(rows, exclude_labels=tag_labels)
    concept = next((c for c in concepts if c["label"] == clean_label), None)
    if concept is None:
        return None
    member_ids = [UUID(mid) for mid in concept["member_ids"][:CONCEPT_PASSAGE_PAD_CAP]]
    pads: List[dict] = []
    if member_ids:
        from sqlalchemy import select as _select
        from database.models import PadStore

        member_rows = (await session.execute(
            _select(
                PadStore.id, PadStore.pad_type, PadStore.data, PadStore.display_name,
            ).where(
                PadStore.owner_id == owner_id,
                PadStore.id.in_(member_ids),
            )
        )).all()
        by_id = {row.id: row for row in member_rows}
        pads = [
            {
                "id": pad_id, "pad_type": by_id[pad_id].pad_type,
                "data": by_id[pad_id].data, "display_name": by_id[pad_id].display_name,
            }
            for pad_id in member_ids if pad_id in by_id
        ]
    return {"count": concept["count"], "pads": pads}


async def concept_passages(
    session: AsyncSession, owner_id: UUID, folder: str, label: str,
) -> Optional[dict]:
    """``{label, folder, passages, truncated}`` or ``None`` (opt-in off
    or not a current concept) -- #498 "cliquer un concept montre
    pourquoi il est relié"."""
    from services.content_terms import find_term_passages
    from services.rag_indexer import extract_text_from_pad
    from types import SimpleNamespace

    clean_label = clean_concept_label(label)
    result = await _concept_member_pads(session, owner_id, folder, clean_label)
    if result is None:
        return None
    passages = []
    for pad in result["pads"]:
        text = extract_text_from_pad(
            SimpleNamespace(pad_type=pad["pad_type"], data=pad["data"])
        )
        for passage in find_term_passages(
            text, clean_label, max_passages=CONCEPT_PASSAGES_PER_PAD,
        ):
            passages.append({
                "pad_id": str(pad["id"]),
                "pad_title": pad["display_name"],
                "excerpt": passage["excerpt"],
                "position": passage["position"],
            })
    return {
        "label": clean_label,
        "folder": clean_folder_name(folder),
        "passages": passages,
        "truncated": result["count"] > len(result["pads"]),
    }
