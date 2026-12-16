"""Verify the real pad-creation path used by the Obsidian importer."""

from types import SimpleNamespace
from uuid import UUID, uuid4
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from cache import RedisClient
from database.models import PadStore, UserStore
from domain.pad import Pad
from routers.pad_router import NewPadRequest, create_new_pad


@pytest.mark.integration
async def test_obsidian_import_payload_persists_markdown_and_vault_folder(
    integration_session, monkeypatch
):
    owner_id = uuid4()
    integration_session.add(UserStore(
        id=owner_id,
        username=f"obsidian-owner-{owner_id}",
        email=f"{owner_id}@example.test",
    ))
    await integration_session.commit()

    monkeypatch.setattr(RedisClient, "get_instance", AsyncMock(return_value=None))
    monkeypatch.setattr(Pad, "cache", AsyncMock())
    owner = SimpleNamespace(id=owner_id)

    imported = await create_new_pad(
        NewPadRequest(
            pad_type="document",
            display_name="Launch notes",
            content="# Launch\n\nImported from an isolated vault.",
            folder="Projects/Launch",
        ),
        owner,
        integration_session,
    )

    stored = await PadStore.get_by_id(integration_session, imported["id"])
    assert stored is not None
    assert stored.owner_id == owner_id
    assert stored.pad_type == "document"
    assert stored.display_name == "Launch notes"
    assert stored.folder == "Projects/Launch"
    # Exact payload, including the schema stamp: since #27 the legacy
    # create path stamps schema_version like PadWriteService already did.
    # The stamp is additive only (unknown keys pass through readers,
    # export envelopes and restore verbatim), so content/format are
    # unchanged and the version key is asserted explicitly, not ignored.
    assert stored.data == {
        "content": "# Launch\n\nImported from an isolated vault.",
        "format": "markdown",
        "schema_version": 1,
    }


@pytest.mark.integration
async def test_obsidian_import_replay_returns_the_same_pad_and_rejects_changed_content(
    integration_session, monkeypatch
):
    owner_id = uuid4()
    integration_session.add(UserStore(
        id=owner_id,
        username=f"obsidian-retry-owner-{owner_id}",
        email=f"{owner_id}@example.test",
    ))
    await integration_session.commit()

    monkeypatch.setattr(RedisClient, "get_instance", AsyncMock(return_value=None))
    monkeypatch.setattr(Pad, "cache", AsyncMock())
    owner = SimpleNamespace(id=owner_id)
    key = "obsidian-import-vault-Projects-Launch-Overview"
    request = NewPadRequest(
        pad_type="document",
        display_name="Overview",
        content="# Launch",
        folder="Projects/Launch",
    )

    first = await create_new_pad(request, owner, integration_session, key)
    replay = await create_new_pad(request, owner, integration_session, key)

    assert first["id"] == replay["id"]
    stored = await PadStore.get_by_id(integration_session, UUID(first["id"]))
    assert stored is not None
    assert stored.data["content"] == "# Launch"
    assert stored.folder == "Projects/Launch"

    with pytest.raises(HTTPException) as error:
        await create_new_pad(
            request.model_copy(update={"content": "different content"}),
            owner,
            integration_session,
            key,
        )
    assert error.value.status_code == 409


@pytest.mark.integration
async def test_notion_csv_database_import_creates_filled_database_atomically(
    integration_session, monkeypatch
):
    owner_id = uuid4()
    integration_session.add(UserStore(
        id=owner_id,
        username=f"notion-owner-{owner_id}",
        email=f"{owner_id}@example.test",
    ))
    await integration_session.commit()

    monkeypatch.setattr(RedisClient, "get_instance", AsyncMock(return_value=None))
    monkeypatch.setattr(Pad, "cache", AsyncMock())
    owner = SimpleNamespace(id=owner_id)
    data = {
        "columns": [{"id": "c1", "name": "Nom"}, {"id": "c2", "name": "Statut"}],
        "rows": [{"id": "r1", "cells": {"c1": "Tâche une", "c2": "En cours"}}],
        "groupBy": None,
    }
    request = NewPadRequest(
        pad_type="database",
        display_name="Tâches",
        data=data,
        folder="Projet",
    )
    key = "vault-import-notion-taches-fixture"

    created = await create_new_pad(request, owner, integration_session, key)
    replay = await create_new_pad(request, owner, integration_session, key)

    assert created["id"] == replay["id"]
    stored = await PadStore.get_by_id(integration_session, UUID(created["id"]))
    assert stored is not None
    assert stored.pad_type == "database"
    assert stored.folder == "Projet"
    assert stored.data["columns"] == data["columns"]
    assert stored.data["rows"] == data["rows"]

    # Initial structured data on a document pad is a client error, never
    # silently dropped.
    with pytest.raises(HTTPException) as error:
        await create_new_pad(
            NewPadRequest(pad_type="document", display_name="Doc", data=data),
            owner,
            integration_session,
            "vault-import-notion-doc-fixture",
        )
    assert error.value.status_code == 422


@pytest.mark.integration
async def test_imported_note_with_embedded_attachment_persists_and_replays(
    integration_session, monkeypatch
):
    """Attachment import embeds data: URIs in the note content (the existing
    paste-image mechanism); the create path must persist them verbatim and
    replay idempotently, while changed attachment bytes under the same key
    conflict instead of silently overwriting."""
    owner_id = uuid4()
    integration_session.add(UserStore(
        id=owner_id,
        username=f"obsidian-att-owner-{owner_id}",
        email=f"{owner_id}@example.test",
    ))
    await integration_session.commit()

    monkeypatch.setattr(RedisClient, "get_instance", AsyncMock(return_value=None))
    monkeypatch.setattr(Pad, "cache", AsyncMock())
    owner = SimpleNamespace(id=owner_id)
    content = (
        "# Page\n\n![img](data:image/png;base64,iVBORw0KGgo=)\n\n"
        "[rapport](data:application/pdf;base64,JVBERi0xLjQ=)"
    )
    request = NewPadRequest(
        pad_type="document", display_name="Page", content=content, folder="Projet"
    )
    key = "vault-import-attachments-fixture"

    created = await create_new_pad(request, owner, integration_session, key)
    replay = await create_new_pad(request, owner, integration_session, key)
    assert created["id"] == replay["id"]

    stored = await PadStore.get_by_id(integration_session, UUID(created["id"]))
    assert stored is not None
    assert stored.data["content"] == content

    with pytest.raises(HTTPException) as error:
        await create_new_pad(
            request.model_copy(update={"content": content.replace("iVBORw0KGgo=", "AAAA")}),
            owner,
            integration_session,
            key,
        )
    assert error.value.status_code == 409
