"""Trash permanent purge + folder rename/delete.

Unit: name normalization. Integration (real PostgreSQL): purge removes
the pad and its dependencies without touching sibling pads, refuses
active/foreign pads whatever the grant, folder rename migrates pads
(trashed included), the folder list, folder members and share links,
and folder delete moves pads to the root while revoking only the
folder's own sharing.
"""

import hashlib
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from application.errors import ConflictError, ResourceNotFoundError, ValidationError
from application.principal import Principal
from application.trash_folders import (
    delete_folder,
    normalize_folder_name,
    purge_trashed_pad,
    rename_folder,
)


def test_normalize_folder_name():
    assert normalize_folder_name("  Mes   projets ") == "Mes projets"
    with pytest.raises(ValidationError):
        normalize_folder_name("   ")
    with pytest.raises(ValidationError):
        normalize_folder_name("x" * 81)


async def _seed(session):
    from database.models import PadStore, UserStore

    ids = {name: uuid4() for name in ("owner", "admin", "other")}
    session.add_all([
        UserStore(
            id=user_id,
            username=f"tf-{name}-{user_id}",
            email=f"tf-{name}-{user_id}@example.test",
            folders=["Maker", "Vide"] if name == "owner" else [],
        )
        for name, user_id in ids.items()
    ])

    def pad(name, owner="owner", folder="Maker", trashed=False):
        return PadStore(
            id=uuid4(),
            owner_id=ids[owner],
            display_name=name,
            data={"content": name, "format": "markdown"},
            sharing_policy="private",
            whitelist=[],
            pad_type="document",
            folder=folder,
            deleted_at=datetime.now(timezone.utc) if trashed else None,
        )

    pads = {
        "active": pad("active"),
        "trashed": pad("trashed", trashed=True),
        "sibling": pad("sibling", folder="Autre"),
        "foreign": pad("foreign", owner="other"),
    }
    session.add_all(list(pads.values()))
    await session.commit()
    return ids, pads


@pytest.mark.integration
async def test_purge_trashed_pad_removes_dependencies_only(integration_session):
    from database.models import AuditEventStore, PadStore, UserStore
    from database.models.conversation_model import AIConversation
    from database.models.embedding_model import PadEmbedding
    from database.models.flashcard_model import FlashcardStore
    from database.models.notification_model import NotificationStore
    from database.models.pad_attachment_chunk_model import PadAttachmentChunkStore
    from database.models.pad_comment_model import PadCommentStore
    from database.models.pad_member_model import PadMemberStore
    from database.models.sharing_model import ShareLinkStore
    from database.models.version_model import PadVersion

    ids, pads = await _seed(integration_session)
    trashed, sibling = pads["trashed"], pads["sibling"]
    owner = Principal(id=ids["owner"])

    # An admin grant on the trashed pad never authorizes a purge, and an
    # active pad cannot be purged at all: both look like "not in trash".
    integration_session.add(PadMemberStore(
        pad_id=trashed.id, user_id=ids["admin"], role="admin"))
    await integration_session.commit()
    assert await purge_trashed_pad(
        integration_session, Principal(id=ids["admin"]), trashed.id) is None
    assert await purge_trashed_pad(
        integration_session, owner, pads["active"].id) is None
    assert await purge_trashed_pad(
        integration_session, owner, pads["foreign"].id) is None

    integration_session.add_all([
        PadVersion(pad_id=trashed.id, data={}, pad_type="document"),
        PadVersion(pad_id=sibling.id, data={}, pad_type="document"),
        PadEmbedding(pad_id=trashed.id, chunk_index=0, chunk_text="x"),
        PadAttachmentChunkStore(
            id=uuid4(), pad_id=trashed.id, attachment_key="a" * 64,
            attachment_name="rapport.pdf", mime="application/pdf", page=1,
            chunk_index=0, text="zanzibar", text_folded="zanzibar"),
        PadCommentStore(pad_id=trashed.id, author_id=ids["owner"], body="hi"),
        ShareLinkStore(
            owner_id=ids["owner"], pad_id=trashed.id,
            token_hash=hashlib.sha256(uuid4().bytes).hexdigest(), role="viewer"),
        AIConversation(owner_id=ids["owner"], pad_id=trashed.id,
                       title="chat", messages=[]),
        FlashcardStore(owner_id=ids["owner"], pad_id=trashed.id,
                       question="q", answer="a", dedupe_key=uuid4().hex,
                       due_day=0),
        NotificationStore(user_id=ids["owner"], type="pad_shared",
                          pad_id=trashed.id, payload={}),
    ])
    user = await UserStore.get_by_id(integration_session, ids["owner"])
    user.open_pads = [trashed.id, sibling.id]
    user.last_selected_pad = trashed.id
    await integration_session.commit()

    result = await purge_trashed_pad(integration_session, owner, trashed.id)
    assert result is not None
    assert result["display_name"] == "trashed"
    assert result["versions"] == 1
    assert result["embeddings"] == 1
    assert result["attachment_chunks"] == 1
    assert result["comments"] == 1
    assert result["members"] == 1
    assert result["share_links"] == 1
    assert result["conversations"] == 1
    assert result["flashcards_detached"] == 1
    assert result["notifications_detached"] == 1

    remaining = (await integration_session.execute(
        select(PadStore.id).where(PadStore.owner_id == ids["owner"])
    )).scalars().all()
    assert set(remaining) == {pads["active"].id, sibling.id}
    # Sibling dependencies survive; detached rows survive without the pad.
    assert (await integration_session.execute(
        select(PadVersion).where(PadVersion.pad_id == sibling.id)
    )).scalars().all()
    card = (await integration_session.execute(
        select(FlashcardStore).where(FlashcardStore.owner_id == ids["owner"])
    )).scalar_one()
    assert card.pad_id is None
    user = await UserStore.get_by_id(integration_session, ids["owner"])
    assert list(user.open_pads) == [sibling.id]
    assert user.last_selected_pad is None
    actions = (await integration_session.execute(
        select(AuditEventStore.action).where(
            AuditEventStore.actor_user_id == ids["owner"])
    )).scalars().all()
    assert "pad.purged" in actions
    # Purging twice is a plain not-found, not an error.
    assert await purge_trashed_pad(integration_session, owner, trashed.id) is None


@pytest.mark.integration
async def test_rename_folder_migrates_pads_grants_and_links(integration_session):
    from database.models import PadStore, UserStore
    from database.models.sharing_model import FolderMemberStore, ShareLinkStore

    ids, pads = await _seed(integration_session)
    owner = Principal(id=ids["owner"])
    integration_session.add_all([
        FolderMemberStore(owner_id=ids["owner"], folder="Maker",
                          user_id=ids["admin"], role="editor"),
        ShareLinkStore(
            owner_id=ids["owner"], folder="Maker",
            token_hash=hashlib.sha256(uuid4().bytes).hexdigest(), role="viewer"),
    ])
    await integration_session.commit()

    # Collision with an existing folder: conflict, never a silent merge.
    with pytest.raises(ConflictError):
        await rename_folder(integration_session, owner, "Maker", "vide")
    with pytest.raises(ResourceNotFoundError):
        await rename_folder(integration_session, owner, "Nope", "Nouveau")

    result = await rename_folder(integration_session, owner, "Maker", "Atelier")
    assert result["renamed"] is True
    assert result["pads_moved"] == 2  # active + trashed
    assert result["folder_members_moved"] == 1
    assert result["share_links_moved"] == 1
    assert result["folders"] == ["Atelier", "Vide"]

    folders = dict((await integration_session.execute(
        select(PadStore.display_name, PadStore.folder)
        .where(PadStore.owner_id == ids["owner"])
    )).all())
    assert folders == {"active": "Atelier", "trashed": "Atelier",
                       "sibling": "Autre"}
    member = (await integration_session.execute(
        select(FolderMemberStore).where(
            FolderMemberStore.owner_id == ids["owner"])
    )).scalar_one()
    assert member.folder == "Atelier"
    user = await UserStore.get_by_id(integration_session, ids["owner"])
    assert list(user.folders) == ["Atelier", "Vide"]

    # Case-only rename of the same folder is allowed; same name is a no-op.
    assert (await rename_folder(
        integration_session, owner, "Atelier", "atelier"))["renamed"] is True
    assert (await rename_folder(
        integration_session, owner, "atelier", "atelier"))["renamed"] is False


@pytest.mark.integration
async def test_delete_folder_moves_pads_to_root_and_revokes_sharing(
        integration_session):
    from database.models import PadStore, UserStore
    from database.models.pad_member_model import PadMemberStore
    from database.models.sharing_model import FolderMemberStore, ShareLinkStore

    ids, pads = await _seed(integration_session)
    owner = Principal(id=ids["owner"])
    integration_session.add_all([
        FolderMemberStore(owner_id=ids["owner"], folder="Maker",
                          user_id=ids["admin"], role="editor"),
        ShareLinkStore(
            owner_id=ids["owner"], folder="Maker",
            token_hash=hashlib.sha256(uuid4().bytes).hexdigest(), role="viewer"),
        # Direct per-pad grant: must survive the folder deletion.
        PadMemberStore(pad_id=pads["active"].id, user_id=ids["admin"],
                       role="viewer"),
    ])
    await integration_session.commit()

    with pytest.raises(ResourceNotFoundError):
        await delete_folder(integration_session, owner, "Nope")

    result = await delete_folder(integration_session, owner, "Maker")
    assert result["pads_moved_to_root"] == 2  # active + trashed, none lost
    assert result["folder_members_revoked"] == 1
    assert result["share_links_revoked"] == 1
    assert result["folders"] == ["Vide"]

    rows = dict((await integration_session.execute(
        select(PadStore.display_name, PadStore.folder)
        .where(PadStore.owner_id == ids["owner"])
    )).all())
    assert rows == {"active": None, "trashed": None, "sibling": "Autre"}
    assert (await integration_session.execute(
        select(PadMemberStore).where(
            PadMemberStore.pad_id == pads["active"].id)
    )).scalars().all()
    user = await UserStore.get_by_id(integration_session, ids["owner"])
    assert list(user.folders) == ["Vide"]

    # Deleting an empty listed folder works and moves nothing.
    result = await delete_folder(integration_session, owner, "Vide")
    assert result["pads_moved_to_root"] == 0
    assert result["folders"] == []
