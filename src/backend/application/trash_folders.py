"""Permanent trash purge and folder rename/delete.

Folders are not rows: a pad carries a folder *name*, the owner carries a
folder list (so empty folders survive), and folder grants / guest links
are keyed by ``(owner_id, folder)`` (issue #63). Renaming or deleting a
folder must therefore move every one of those references in a single
transaction, or inheritance would silently break (or resurrect under the
old name when a trashed pad is restored).

Safety rules, by design:

- Permanent deletion only ever applies to a pad already in the trash and
  only for its owner (``delete`` is owner-only in the #63 matrix; an
  admin/editor/viewer grant never purges). An active pad, someone else's
  pad and a missing pad are indistinguishable: ``None`` -> 404.
- Deleting a folder never deletes pads: every pad in it (trashed ones
  included) moves to the root (``folder = NULL``). What does end is the
  folder's own sharing: folder members and folder share links are
  revoked, because they targeted the folder that no longer exists.
  Direct per-pad grants are untouched.
- Renaming onto an existing folder is a conflict (409), never a silent
  merge: merging would widen/narrow inherited access without saying so.
  A case-only rename of the same folder is allowed.
"""

from typing import Any, Optional
from uuid import UUID

from sqlalchemy import any_, delete as sa_delete
from sqlalchemy import select as sa_select, update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from application.audit import record_audit
from application.errors import ConflictError, ResourceNotFoundError, ValidationError
from application.principal import Principal
from database.models.conversation_model import AIConversation
from database.models.embedding_model import PadEmbedding
from database.models.flashcard_model import FlashcardStore
from database.models.folder_concept_model import (
    FolderConceptSettingStore,
    GraphConceptHideStore,
)
from database.models.notification_model import NotificationStore
from database.models.pad_attachment_chunk_model import PadAttachmentChunkStore
from database.models.pad_comment_model import PadCommentStore
from database.models.pad_member_model import PadMemberStore
from database.models.pad_model import PadStore
from database.models.sharing_model import FolderMemberStore, ShareLinkStore
from database.models.user_model import UserStore
from database.models.version_model import PadVersion
from domain.folder_names import normalize_folder_names

MAX_FOLDER_NAME = 80


def normalize_folder_name(raw: str) -> str:
    """Same normalization as folder creation, but never silently truncate."""
    name = " ".join((raw or "").strip().split())
    if not name:
        raise ValidationError("Folder name is required")
    if len(name) > MAX_FOLDER_NAME:
        raise ValidationError(
            f"Folder name must be at most {MAX_FOLDER_NAME} characters"
        )
    return name


async def purge_trashed_pad(
    session: AsyncSession, principal: Principal, pad_id: UUID
) -> Optional[dict[str, Any]]:
    """Permanently delete one trashed pad owned by ``principal``.

    Returns per-dependency counts, or ``None`` when the pad is not in
    this owner's trash (active, foreign or missing). Dependencies are
    deleted explicitly in one transaction instead of relying on FK
    cascades alone, so the outcome is identical whatever the deployed
    schema's ``ON DELETE`` clauses happen to be. Flashcards and
    notifications survive detached (``pad_id = NULL``), matching their
    ``ON DELETE SET NULL`` design; webhook delivery logs and audit
    events survive by design too.
    """
    store = (
        await session.execute(
            sa_select(PadStore).where(
                PadStore.id == pad_id,
                PadStore.owner_id == principal.id,
                PadStore.deleted_at.is_not(None),
            )
        )
    ).scalar_one_or_none()
    if store is None:
        return None

    counts: dict[str, int] = {}
    for label, model in (
        ("versions", PadVersion),
        ("embeddings", PadEmbedding),
        ("attachment_chunks", PadAttachmentChunkStore),
        ("comments", PadCommentStore),
        ("members", PadMemberStore),
        ("share_links", ShareLinkStore),
        ("conversations", AIConversation),
    ):
        result = await session.execute(
            sa_delete(model).where(model.pad_id == pad_id)
        )
        counts[label] = result.rowcount or 0
    for label, model in (
        ("flashcards_detached", FlashcardStore),
        ("notifications_detached", NotificationStore),
    ):
        result = await session.execute(
            sa_update(model).where(model.pad_id == pad_id).values(pad_id=None)
        )
        counts[label] = result.rowcount or 0

    # No user (owner or former member) keeps a dangling open/last pad.
    users = (
        await session.execute(
            sa_select(UserStore).where(
                (UserStore.last_selected_pad == pad_id)
                | (pad_id == any_(UserStore.open_pads))
            )
        )
    ).scalars().all()
    for user in users:
        if user.last_selected_pad == pad_id:
            user.last_selected_pad = None
        if user.open_pads and pad_id in user.open_pads:
            user.open_pads = [pid for pid in user.open_pads if pid != pad_id]

    display_name = store.display_name
    await session.execute(sa_delete(PadStore).where(PadStore.id == pad_id))
    await record_audit(
        session,
        principal,
        action="pad.purged",
        resource_type="pad",
        resource_id=pad_id,
        metadata={"display_name": display_name, **counts},
    )
    await session.commit()
    return {"id": str(pad_id), "display_name": display_name, **counts}


async def _folder_state(
    session: AsyncSession, owner_id: UUID
) -> tuple[UserStore, list[str]]:
    user = await UserStore.get_by_id(session, owner_id)
    if user is None:
        raise ResourceNotFoundError("User not found")
    folders = normalize_folder_names(user.folders)
    return user, folders


async def _known_folder_names(
    session: AsyncSession, owner_id: UUID, listed: list[str]
) -> set[str]:
    """Every name that currently means a folder for this owner.

    The persisted list (empty folders), names carried by pads (trashed
    included, so a restore cannot resurrect a renamed/deleted folder)
    and names targeted by folder grants or guest links.
    """
    names = set(listed)
    for model, column in (
        (PadStore, PadStore.folder),
        (FolderMemberStore, FolderMemberStore.folder),
        (ShareLinkStore, ShareLinkStore.folder),
    ):
        rows = (
            await session.execute(
                sa_select(column).where(
                    model.owner_id == owner_id, column.is_not(None)
                ).distinct()
            )
        ).scalars().all()
        names.update(str(row) for row in rows if row)
    return names


def _resolve_existing(known: set[str], folder: str) -> Optional[str]:
    """The stored spelling of ``folder`` (exact first, then casefold)."""
    if folder in known:
        return folder
    return next((n for n in known if n.casefold() == folder.casefold()), None)


async def rename_folder(
    session: AsyncSession, principal: Principal, folder: str, new_name: str,
    *, commit: bool = True, reason: Optional[str] = None,
) -> dict[str, Any]:
    """Rename one of the owner's folders everywhere it is referenced."""
    target = normalize_folder_name(new_name)
    user, listed = await _folder_state(session, principal.id)
    known = await _known_folder_names(session, principal.id, listed)
    current = _resolve_existing(known, " ".join((folder or "").strip().split()))
    if current is None:
        raise ResourceNotFoundError("Folder not found")
    if current == target:
        return {
            "folders": listed,
            "folder": current,
            "previous": current,
            "renamed": False,
            "pads_moved": 0,
        }
    clash = _resolve_existing(known - {current}, target)
    if clash is not None:
        raise ConflictError(f'Folder "{clash}" already exists')

    pads = await session.execute(
        sa_update(PadStore)
        .where(PadStore.owner_id == principal.id, PadStore.folder == current)
        .values(folder=target, updated_at=PadStore.updated_at)
    )
    members = await session.execute(
        sa_update(FolderMemberStore)
        .where(
            FolderMemberStore.owner_id == principal.id,
            FolderMemberStore.folder == current,
        )
        .values(folder=target)
    )
    links = await session.execute(
        sa_update(ShareLinkStore)
        .where(
            ShareLinkStore.owner_id == principal.id,
            ShareLinkStore.folder == current,
        )
        .values(folder=target)
    )
    # #498: the folder's concept opt-in and hidden-concept labels move
    # with it, like every other folder-keyed table above. A rename
    # onto an existing folder is already rejected (409) above, so
    # there is never a (owner, target) row already in the way.
    await session.execute(
        sa_update(FolderConceptSettingStore)
        .where(
            FolderConceptSettingStore.owner_id == principal.id,
            FolderConceptSettingStore.folder == current,
        )
        .values(folder=target)
    )
    await session.execute(
        sa_update(GraphConceptHideStore)
        .where(
            GraphConceptHideStore.owner_id == principal.id,
            GraphConceptHideStore.folder == current,
        )
        .values(folder=target)
    )
    folders = [target if name == current else name for name in listed]
    if target not in folders:
        folders.append(target)
    folders.sort(key=str.casefold)
    await session.execute(
        sa_update(UserStore).where(UserStore.id == principal.id).values(folders=folders)
    )
    await record_audit(
        session,
        principal,
        action="folder.renamed",
        resource_type="folder",
        metadata={
            "previous": current,
            "folder": target,
            "pads_moved": pads.rowcount or 0,
            "folder_members_moved": members.rowcount or 0,
            "share_links_moved": links.rowcount or 0,
            "reason": (str(reason)[:500] if reason else None),
        },
    )
    if commit:
        await session.commit()
    return {
        "folders": folders,
        "folder": target,
        "previous": current,
        "renamed": True,
        "pads_moved": pads.rowcount or 0,
        "folder_members_moved": members.rowcount or 0,
        "share_links_moved": links.rowcount or 0,
    }


async def delete_folder(
    session: AsyncSession, principal: Principal, folder: str,
    *, commit: bool = True, reason: Optional[str] = None,
) -> dict[str, Any]:
    """Delete one of the owner's folders; its pads move to the root.

    Pads are never deleted here. Folder members and folder share links
    are revoked (they targeted this folder); direct per-pad grants and
    pad contents are untouched.
    """
    user, listed = await _folder_state(session, principal.id)
    known = await _known_folder_names(session, principal.id, listed)
    current = _resolve_existing(known, " ".join((folder or "").strip().split()))
    if current is None:
        raise ResourceNotFoundError("Folder not found")

    pads = await session.execute(
        sa_update(PadStore)
        .where(PadStore.owner_id == principal.id, PadStore.folder == current)
        .values(folder=None, updated_at=PadStore.updated_at)
    )
    members = await session.execute(
        sa_delete(FolderMemberStore).where(
            FolderMemberStore.owner_id == principal.id,
            FolderMemberStore.folder == current,
        )
    )
    links = await session.execute(
        sa_delete(ShareLinkStore).where(
            ShareLinkStore.owner_id == principal.id,
            ShareLinkStore.folder == current,
        )
    )
    # #498: a deleted folder's concept opt-in and hidden-concept
    # labels go with it -- a vanished folder never leaves a dangling
    # setting an old name could later resurrect.
    await session.execute(
        sa_delete(FolderConceptSettingStore).where(
            FolderConceptSettingStore.owner_id == principal.id,
            FolderConceptSettingStore.folder == current,
        )
    )
    await session.execute(
        sa_delete(GraphConceptHideStore).where(
            GraphConceptHideStore.owner_id == principal.id,
            GraphConceptHideStore.folder == current,
        )
    )
    folders = [name for name in listed if name != current]
    await session.execute(
        sa_update(UserStore).where(UserStore.id == principal.id).values(folders=folders)
    )
    await record_audit(
        session,
        principal,
        action="folder.deleted",
        resource_type="folder",
        metadata={
            "folder": current,
            "pads_moved_to_root": pads.rowcount or 0,
            "folder_members_revoked": members.rowcount or 0,
            "share_links_revoked": links.rowcount or 0,
            "reason": (str(reason)[:500] if reason else None),
        },
    )
    if commit:
        await session.commit()
    return {
        "folders": folders,
        "folder": current,
        "pads_moved_to_root": pads.rowcount or 0,
        "folder_members_revoked": members.rowcount or 0,
        "share_links_revoked": links.rowcount or 0,
    }
