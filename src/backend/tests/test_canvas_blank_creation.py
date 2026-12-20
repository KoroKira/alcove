"""A new canvas is born blank on every creation channel.

Regression: ``POST /api/pad/new`` used to keep the seeded
``templates/default.json`` scene (20 elements, a Dashboard embed)
while the API v1 path created an empty canvas. Same gesture, two
results. Existing pads are never touched by this fix.
"""

from types import SimpleNamespace
from uuid import UUID, uuid4
from unittest.mock import AsyncMock

import pytest

from application.pad_writes import PadWriteService, _initial_data, initial_canvas_data
from application.principal import Principal
from cache import RedisClient
from database.models import PadStore, UserStore
from domain.pad import Pad
from routers.pad_router import NewPadRequest, create_new_pad


def test_initial_canvas_data_is_truly_blank():
    owner = uuid4()
    assert initial_canvas_data(owner) == {
        "elements": [],
        "files": {},
        "appState": {str(owner): {}},
    }
    assert _initial_data(owner, "canvas", None) == initial_canvas_data(owner)


def test_initial_canvas_data_normalises_a_template_scene():
    owner = uuid4()
    scene = {
        "elements": [{"id": "a", "type": "rectangle", "isDeleted": False}],
        "appState": {"gridModeEnabled": True},
    }
    data = initial_canvas_data(owner, scene)
    assert data["elements"] == scene["elements"]
    assert data["files"] == {}
    assert data["appState"] == {str(owner): {"gridModeEnabled": True}}
    # Deep copy: mutating the caller's scene must not reach the pad.
    scene["elements"][0]["id"] = "mutated"
    assert data["elements"][0]["id"] == "a"


async def _owner(session, monkeypatch):
    owner_id = uuid4()
    session.add(UserStore(
        id=owner_id,
        username=f"canvas-owner-{owner_id}",
        email=f"{owner_id}@example.test",
    ))
    await session.commit()
    monkeypatch.setattr(RedisClient, "get_instance", AsyncMock(return_value=None))
    monkeypatch.setattr(Pad, "cache", AsyncMock())
    return SimpleNamespace(id=owner_id)


@pytest.mark.integration
async def test_legacy_endpoint_creates_blank_canvas_with_french_name(
    integration_session, monkeypatch
):
    owner = await _owner(integration_session, monkeypatch)
    created = await create_new_pad(
        NewPadRequest(pad_type="canvas"), owner, integration_session, None
    )
    stored = await PadStore.get_by_id(integration_session, UUID(created["id"]))
    assert stored.display_name == "Page de dessin"
    assert stored.data["elements"] == []
    assert stored.data["files"] == {}
    assert stored.data["appState"] == {str(owner.id): {}}


@pytest.mark.integration
async def test_both_endpoints_create_the_same_blank_canvas(
    integration_session, monkeypatch
):
    owner = await _owner(integration_session, monkeypatch)
    legacy = await create_new_pad(
        NewPadRequest(pad_type="canvas", display_name="Croquis"),
        owner, integration_session, None,
    )
    v1, _replayed = await PadWriteService(integration_session).create_pad(
        Principal(id=owner.id),
        display_name="Croquis",
        pad_type="canvas",
        content=None,
    )
    legacy_store = await PadStore.get_by_id(integration_session, UUID(legacy["id"]))
    v1_store = await PadStore.get_by_id(integration_session, UUID(v1["id"]))
    for key in ("elements", "files", "appState"):
        assert legacy_store.data[key] == v1_store.data[key]


@pytest.mark.integration
async def test_template_scene_lands_at_creation_not_after(
    integration_session, monkeypatch
):
    owner = await _owner(integration_session, monkeypatch)
    created = await create_new_pad(
        NewPadRequest(
            pad_type="canvas",
            display_name="Réunion",
            data={
                "elements": [{"id": "t1", "type": "text", "text": "Réunion",
                              "isDeleted": False}],
                "files": {},
                "appState": {"gridModeEnabled": True},
            },
        ),
        owner, integration_session, None,
    )
    stored = await PadStore.get_by_id(integration_session, UUID(created["id"]))
    assert [e["id"] for e in stored.data["elements"]] == ["t1"]
    assert stored.data["appState"] == {str(owner.id): {"gridModeEnabled": True}}
