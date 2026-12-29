"""One-click restore of an Alcove export archive (issue #59).

Two endpoints, both authenticated and owner-scoped:

* ``POST /api/pad/restore/preview`` — dry-run: validate the archive and
  report what *would* be created (counts, folders, errors, warnings,
  name collisions with the importer's existing pads). Writes nothing.
* ``POST /api/pad/restore`` — apply: same validation, then one transaction
  inserting every pad with a fresh UUID owned by the importer. Nothing is
  overwritten or deleted; restoring twice creates copies and says so in
  the report. Any failure rolls the whole restore back. Internal
  ``![[sync:<id>]]`` references between restored pads (#505) are rewritten
  to the fresh ids so embeds keep resolving after the round-trip.

The public demo's read-only guard blocks both POSTs like every other
mutation (services/demo_mode.py), so the demo cannot be restored into.
"""

from __future__ import annotations

import logging
import os
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select as sa_select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from application.pad_restore import (
    RestorePlan,
    parse_restore_archive,
    remap_sync_block_refs,
)
from database.database import get_session
from database.models import PadStore
from dependencies import UserSession, require_auth
from domain.folder_names import normalize_folder_names

logger = logging.getLogger(__name__)

restore_router = APIRouter()

# Mirrored by the streaming ASGI guard in services/upload_cap.py so an
# oversized body is refused before Starlette spools it all to disk.
RESTORE_MAX_BYTES = int(os.getenv("RESTORE_MAX_BYTES", str(100 * 1024 * 1024)))

# Lot D: one restore (preview included — it parses the same archive)
# at a time per process. Parsing holds the whole archive + plan in
# RAM and applying inserts a whole library in one transaction; a
# concurrent caller gets 429 immediately instead of doubling that.
from services.heavy_ops import SingleSlotGate as _SingleSlotGate

_restore_gate = _SingleSlotGate("restore")


def _acquire_restore_slot() -> None:
    if not _restore_gate.try_acquire():
        raise HTTPException(
            429,
            "Une restauration est déjà en cours, réessayez dans quelques instants",
            headers={"Retry-After": "60"},
        )


async def _read_upload_capped(file: UploadFile, max_bytes: int) -> bytes:
    """Read the archive in chunks, aborting with 413 past the cap."""
    size = getattr(file, "size", None)
    if size is not None and size > max_bytes:
        raise HTTPException(413, "Archive trop volumineuse")
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(1024 * 1024):
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(413, "Archive trop volumineuse")
        chunks.append(chunk)
    if total == 0:
        raise HTTPException(422, "Archive vide")
    return b"".join(chunks)


async def _parse_upload(file: UploadFile) -> RestorePlan:
    raw = await _read_upload_capped(file, RESTORE_MAX_BYTES)
    # ZIP parsing + JSON validation over up to 10k pads is CPU work; keep
    # it off the event loop like the export builder.
    return await run_in_threadpool(parse_restore_archive, raw)


async def _name_collisions(session: AsyncSession, owner_id: Any, plan: RestorePlan) -> int:
    """Active pads the importer already owns with the same (folder, name).

    Collisions are never overwritten — restored pads are copies with fresh
    ids — but the count is reported so a double restore is explicit.
    """
    wanted = {(pad.folder, pad.display_name) for pad in plan.pads if not pad.trashed}
    if not wanted:
        return 0
    stmt = sa_select(PadStore.folder, PadStore.display_name).where(
        PadStore.owner_id == owner_id,
        PadStore.deleted_at.is_(None),
    )
    existing = {(folder, name) for folder, name in (await session.execute(stmt)).all()}
    return sum(
        1 for pad in plan.pads if not pad.trashed and (pad.folder, pad.display_name) in existing
    )


@restore_router.post("/restore/preview")
async def restore_preview(
    file: UploadFile = File(...),
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Dry-run an export archive: validate everything, write nothing."""
    _acquire_restore_slot()
    try:
        plan = await _parse_upload(file)
        summary = plan.summary()
        summary["name_collisions"] = (
            await _name_collisions(session, user.id, plan) if plan.valid else 0
        )
        return summary
    finally:
        _restore_gate.release()


@restore_router.post("/restore")
async def restore_archive(
    file: UploadFile = File(...),
    include_trash: bool = Form(True),
    include_flashcards: bool = Form(True),
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Restore entry point: single-slot gate (lot D), then the impl."""
    _acquire_restore_slot()
    try:
        return await _restore_archive_impl(
            file=file,
            include_trash=include_trash,
            include_flashcards=include_flashcards,
            user=user,
            session=session,
        )
    finally:
        _restore_gate.release()


async def _restore_archive_impl(
    file: UploadFile = File(...),
    include_trash: bool = Form(True),
    include_flashcards: bool = Form(True),
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Restore an export archive as fresh private copies owned by the caller.

    One transaction: pads, flashcards and the folder union commit together
    or not at all. Original ``created_at``/``deleted_at`` are preserved;
    ``updated_at`` is the restore time. Sharing is never restored.
    """
    from database.models.flashcard_model import (
        FlashcardStore,
        dedupe_key,
        normalize_question,
    )
    from database.models.user_model import UserStore

    plan = await _parse_upload(file)
    if not plan.valid:
        raise HTTPException(
            422,
            {
                "message": "Archive invalide, rien n'a été restauré",
                "errors": [issue.to_dict() for issue in plan.errors],
            },
        )

    real_user = await UserStore.get_by_id(session, user.id)
    if not real_user:
        raise HTTPException(status_code=401)

    collisions = await _name_collisions(session, real_user.id, plan)
    # #62 strict: restored copies land in the caller's default
    # workspace (the archive's workspace ids belong to another
    # instance/account and are never trusted).
    from application.workspaces import ensure_default_workspace

    restore_workspace_id = (await ensure_default_workspace(session, real_user)).id
    pads_to_restore = [pad for pad in plan.pads if include_trash or not pad.trashed]
    skipped_trash = len(plan.pads) - len(pads_to_restore)

    # Built fully up front (not incrementally) so a sync block referenced
    # later in the archive still gets a remapped ref on the host pad that
    # comes before it in iteration order.
    id_map: dict[str, Any] = {pad.old_id: uuid4() for pad in pads_to_restore}
    sync_id_map = {old: str(new) for old, new in id_map.items()}
    try:
        for pad in pads_to_restore:
            new_id = id_map[pad.old_id]
            store = PadStore(
                id=new_id,
                owner_id=real_user.id,
                display_name=pad.display_name,
                data=remap_sync_block_refs(pad.data, sync_id_map),
                pad_type=pad.pad_type,
                folder=pad.folder,
                tags=pad.tags,
                theme=pad.theme,
                is_scratch=False,
                sharing_policy="private",
                whitelist=[],
                thumbnail_url=pad.thumbnail_url,
                source_url=pad.source_url,
                source_type=pad.source_type,
                source_author=pad.source_author,
                source_transform=pad.source_transform,
                ingested_at=pad.ingested_at,
                deleted_at=pad.deleted_at,
                workspace_id=restore_workspace_id,
            )
            if pad.created_at is not None:
                store.created_at = pad.created_at
            session.add(store)

        flashcards_created = 0
        flashcards_skipped = 0
        if include_flashcards and plan.flashcards:
            existing_rows = (
                await session.execute(
                    sa_select(
                        FlashcardStore.dedupe_key,
                        FlashcardStore.question,
                        FlashcardStore.pad_title,
                    ).where(FlashcardStore.owner_id == real_user.id)
                )
            ).all()
            existing_keys = {row[0] for row in existing_rows}
            # A re-restore lands cards on yet another fresh pad id, so the
            # (owner, dedupe_key) rule alone would duplicate them; also
            # dedupe on normalized question + source pad title.
            existing_pairs = {
                (normalize_question(row[1]), row[2] or "") for row in existing_rows
            }
            for card in plan.flashcards:
                new_pad_id = id_map.get(card.old_pad_id) if card.old_pad_id else None
                key = dedupe_key(card.question, new_pad_id)
                pair = (normalize_question(card.question), card.pad_title or "")
                if key in existing_keys or pair in existing_pairs:
                    flashcards_skipped += 1
                    continue
                existing_keys.add(key)
                existing_pairs.add(pair)
                session.add(
                    FlashcardStore(
                        owner_id=real_user.id,
                        pad_id=new_pad_id,
                        pad_title=card.pad_title,
                        question=card.question,
                        answer=card.answer,
                        source_excerpt=card.source_excerpt,
                        source_timestamp_seconds=card.source_timestamp_seconds,
                        origin=card.origin,
                        dedupe_key=key,
                        due_day=card.due_day,
                        stability=card.stability,
                        difficulty=card.difficulty,
                        reps=card.reps,
                        lapses=card.lapses,
                        state=card.state,
                        last_review_day=card.last_review_day,
                    )
                )
                flashcards_created += 1

        # Folder union: restored folders (from user.json and pad folders)
        # are added, existing ones are never removed.
        current_folders = normalize_folder_names(real_user.folders)
        wanted_folders = list(plan.folders)
        for pad in pads_to_restore:
            if pad.folder and pad.folder not in wanted_folders:
                wanted_folders.append(pad.folder)
        folders_added = [f for f in wanted_folders if f not in current_folders]
        if folders_added:
            real_user.folders = [*current_folders, *folders_added]

        await session.commit()
    except Exception:
        await session.rollback()
        logger.exception("restore failed for user %s; rolled back", real_user.id)
        raise HTTPException(
            500, "Échec de la restauration, rien n'a été écrit (rollback)"
        )

    report = {
        "restored_pads": len(pads_to_restore),
        "restored_active_pads": sum(1 for pad in pads_to_restore if not pad.trashed),
        "restored_trashed_pads": sum(1 for pad in pads_to_restore if pad.trashed),
        "skipped_trashed_pads": skipped_trash,
        "flashcards_created": flashcards_created,
        "flashcards_skipped_duplicates": flashcards_skipped,
        "folders_added": folders_added,
        "name_collisions": collisions,
        "warnings": [issue.to_dict() for issue in plan.warnings],
        # Old -> new id mapping so clients can remap deep links if wanted.
        "id_map": {old: str(new) for old, new in id_map.items()},
    }
    logger.info(
        "restore for user %s: %d pads (%d trashed), %d flashcards, %d folders",
        real_user.id,
        report["restored_pads"],
        report["restored_trashed_pads"],
        flashcards_created,
        len(folders_added),
    )
    return report
