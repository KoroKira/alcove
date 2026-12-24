"""Dupliquer un pad : copie privée du contenu, sans le partage."""

from types import SimpleNamespace
from uuid import UUID, uuid4
from unittest.mock import AsyncMock

import pytest

from cache import RedisClient
from database.models import PadStore, UserStore
from domain.pad import Pad
from routers.pad_router import DuplicatePadRequest, duplicate_pad


@pytest.mark.integration
async def test_duplicate_copies_content_not_sharing(integration_session, monkeypatch):
    owner_id = uuid4()
    integration_session.add(UserStore(
        id=owner_id,
        username=f"dup-owner-{owner_id}",
        email=f"{owner_id}@example.test",
    ))
    await integration_session.commit()
    monkeypatch.setattr(RedisClient, "get_instance", AsyncMock(return_value=None))
    monkeypatch.setattr(Pad, "cache", AsyncMock())

    source = SimpleNamespace(
        id=uuid4(), owner_id=owner_id, display_name="Note source",
        pad_type="document", folder="Maker", tags=["a", "b"], theme=None,
        workspace_id=None,
        data={"content": "# Salut\n\nCorps", "format": "markdown"},
    )
    user = SimpleNamespace(id=owner_id)
    created = await duplicate_pad(
        DuplicatePadRequest(display_name="Note source (copie)"),
        (source, user), integration_session,
    )
    assert created["display_name"] == "Note source (copie)"
    assert created["id"] != str(source.id)
    stored = await PadStore.get_by_id(integration_session, UUID(created["id"]))
    assert stored.owner_id == owner_id
    assert stored.pad_type == "document"
    assert stored.folder == "Maker"
    assert stored.tags == ["a", "b"]
    assert stored.data["content"] == "# Salut\n\nCorps"
    assert stored.sharing_policy == "private"
    # Deep copy: mutating the source data must not reach the copy.
    source.data["content"] = "muté"
    assert stored.data["content"] == "# Salut\n\nCorps"
