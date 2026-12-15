"""Verify the pad-creation path used by the Recall importer.

A ~12k-card Recall import must be one request per card: tags and the
source URL (provenance) are attached at creation, and the deterministic
idempotency key makes re-importing the same export a no-op.
"""

from types import SimpleNamespace
from uuid import UUID, uuid4
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from cache import RedisClient
from database.models import PadStore, UserStore
from domain.pad import Pad
from routers.pad_router import NewPadRequest, create_new_pad


async def _owner(session, monkeypatch):
    owner_id = uuid4()
    session.add(UserStore(
        id=owner_id,
        username=f"recall-owner-{owner_id}",
        email=f"{owner_id}@example.test",
    ))
    await session.commit()
    monkeypatch.setattr(RedisClient, "get_instance", AsyncMock(return_value=None))
    monkeypatch.setattr(Pad, "cache", AsyncMock())
    return SimpleNamespace(id=owner_id)


@pytest.mark.integration
async def test_recall_import_create_persists_tags_and_source_url(
    integration_session, monkeypatch
):
    owner = await _owner(integration_session, monkeypatch)
    request = NewPadRequest(
        pad_type="document",
        display_name="Comprendre les embeddings",
        content="# Résumé\n\nProvenance Recall.",
        folder="Recall",
        tags=["recall/import", "ia/embeddings", "#rag"],
        source_url="https://www.youtube.com/watch?v=abc123XYZ",
    )
    key = "recall-import-" + "a" * 64

    created = await create_new_pad(request, owner, integration_session, key)
    stored = await PadStore.get_by_id(integration_session, UUID(created["id"]))
    assert stored is not None
    assert stored.folder == "Recall"
    assert stored.tags == ["recall/import", "ia/embeddings", "rag"]
    assert stored.source_url == "https://www.youtube.com/watch?v=abc123XYZ"

    # Re-importing the same export replays instead of duplicating.
    replay = await create_new_pad(request, owner, integration_session, key)
    assert replay["id"] == created["id"]


@pytest.mark.integration
async def test_recall_import_create_rejects_non_http_source_url(
    integration_session, monkeypatch
):
    owner = await _owner(integration_session, monkeypatch)
    with pytest.raises(HTTPException) as error:
        await create_new_pad(
            NewPadRequest(
                pad_type="document",
                display_name="Carte suspecte",
                content="corps",
                folder="Recall",
                tags=["recall/import"],
                source_url="javascript:alert(1)",
            ),
            owner,
            integration_session,
            "recall-import-" + "b" * 64,
        )
    assert error.value.status_code == 422
