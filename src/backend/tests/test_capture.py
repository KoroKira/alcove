"""Zero-friction capture: POST /api/v1/capture + CaptureService."""

import asyncio
import base64
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.router import (
    get_capture_service,
    get_pad_query_service,
    require_v1_auth,
    v1_router,
)
from application.capture import CaptureService, extract_url, validate_screenshot
from application.errors import ValidationError
from application.principal import ALL_EXTERNAL_SCOPES, Principal

USER_ID = uuid4()


def pad_summary(**overrides):
    base = {
        "id": str(uuid4()),
        "owner_id": str(USER_ID),
        "display_name": "Captured",
        "created_at": None,
        "updated_at": None,
        "sharing_policy": "private",
        "theme": None,
        "is_scratch": False,
        "pad_type": "document",
        "tags": ["capture"],
        "folder": None,
        "thumbnail_url": None,
        "source_url": None,
        "source_type": "capture",
        "source_author": None,
        "source_transform": None,
        "ingested_at": None,
    }
    base.update(overrides)
    return base


class FakePadWrites:
    def __init__(self):
        self.calls = []
        self.append_calls = []

    async def append_capture(self, principal, pad_id, **kwargs):
        self.append_calls.append((principal, pad_id, kwargs))
        return pad_summary(id=str(pad_id), display_name="Destination"), False

    async def create_pad(self, principal, **kwargs):
        self.calls.append((principal, kwargs))
        return pad_summary(
            display_name=kwargs["display_name"],
            tags=kwargs["tags"],
            source_url=kwargs.get("source_url"),
            source_type=kwargs.get("source_type"),
        ), False


def make_service(fetcher=None):
    writes = FakePadWrites()
    return CaptureService(writes, fetcher=fetcher), writes


def principal(scopes=("capture:write",)):
    return Principal(id=USER_ID, auth_type="api_token", scopes=frozenset(scopes))


def test_capture_scope_is_a_known_external_scope():
    assert "capture:write" in ALL_EXTERNAL_SCOPES


def test_text_capture_keeps_text_verbatim_and_never_fetches():
    async def fetcher(url):  # pragma: no cover - must not run
        raise AssertionError("text capture must not fetch")

    service, writes = make_service(fetcher)
    pad, replayed, fetched = asyncio.run(
        service.capture(
            principal(),
            url="https://example.com/article",
            text="Selected sentence.",
            title="My selection",
        )
    )
    assert not replayed and not fetched
    _, kwargs = writes.calls[0]
    assert kwargs["pad_type"] == "document"
    assert kwargs["display_name"] == "My selection"
    assert kwargs["content"].startswith("Selected sentence.")
    assert "https://example.com/article" in kwargs["content"]
    assert kwargs["source_url"] == "https://example.com/article"
    assert kwargs["source_type"] == "capture"
    assert kwargs["tags"] == ["capture"]
    assert pad["display_name"] == "My selection"


def test_url_only_capture_fetches_and_extracts():
    async def fetcher(url):
        assert url == "https://example.com/post"
        return {
            "title": "Fetched title",
            "markdown": "# Hello\n\nBody.",
            "source_type": "web",
            "metadata": {"source_url": url},
        }

    service, writes = make_service(fetcher)
    _, _, fetched = asyncio.run(
        service.capture(principal(), url="https://example.com/post")
    )
    assert fetched
    _, kwargs = writes.calls[0]
    assert kwargs["display_name"] == "Fetched title"
    assert "# Hello" in kwargs["content"]
    assert kwargs["source_type"] == "web"


def test_shared_text_promotes_embedded_url_to_source():
    service, writes = make_service()
    asyncio.run(
        service.capture(principal(), text="Regarde ça https://example.com/x).")
    )
    _, kwargs = writes.calls[0]
    assert kwargs["source_url"] == "https://example.com/x"
    assert extract_url("rien ici") is None


def test_capture_requires_url_or_text_and_http_scheme():
    service, _ = make_service()
    with pytest.raises(ValidationError):
        asyncio.run(service.capture(principal()))
    with pytest.raises(ValidationError):
        asyncio.run(service.capture(principal(), url="javascript:alert(1)"))
    with pytest.raises(ValidationError):
        asyncio.run(service.capture(principal(), text="x" * 200_001))


def make_client(scopes):
    app = FastAPI()
    app.include_router(v1_router)
    service, writes = make_service()
    app.dependency_overrides[require_v1_auth] = lambda: principal(scopes)
    app.dependency_overrides[get_capture_service] = lambda: service
    return TestClient(app), writes


def test_capture_endpoint_accepts_capture_write_token():
    client, writes = make_client(("capture:write",))
    response = client.post(
        "/api/v1/capture",
        json={"text": "Une idée", "title": "Idée"},
        headers={"Idempotency-Key": "ext-1"},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["fetched"] is False
    assert body["pad"]["display_name"] == "Idée"
    assert writes.calls[0][1]["idempotency_key"] == "ext-1"


def test_capture_endpoint_rejects_read_only_and_pads_write_tokens():
    # The point of the narrow scope: other tokens do not silently gain
    # capture, and a capture token gains nothing else (checked by the
    # generic scope dependency on every other route).
    for scopes in [("pads:read",), ("pads:write",)]:
        client, writes = make_client(scopes)
        response = client.post("/api/v1/capture", json={"text": "x"})
        assert response.status_code == 403
        assert response.json()["detail"]["required_scope"] == "capture:write"
        assert writes.calls == []


def test_capture_endpoint_validation_error_shape():
    client, _ = make_client(("capture:write",))
    response = client.post("/api/v1/capture", json={})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "validation_error"


# --- Web clipper #66: screenshot, destination picker, append ---

PNG_1PX = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII="
SCREENSHOT = f"data:image/png;base64,{PNG_1PX}"


def test_screenshot_capture_embeds_image_and_never_fetches():
    async def fetcher(url):  # pragma: no cover - must not run
        raise AssertionError("screenshot capture must not fetch")

    service, writes = make_service(fetcher)
    pad, _, fetched = asyncio.run(
        service.capture(
            principal(),
            url="https://example.com/page",
            title="Page",
            screenshot=SCREENSHOT,
            kind="screenshot",
        )
    )
    assert not fetched
    _, kwargs = writes.calls[0]
    assert f"![Page]({SCREENSHOT})" in kwargs["content"]
    assert "Source : https://example.com/page" in kwargs["content"]
    assert kwargs["tags"] == ["capture", "clip-screenshot"]
    assert pad["display_name"] == "Page"


def test_screenshot_validation_rejects_svg_and_mismatched_magic():
    svg = "data:image/svg+xml;base64," + base64.b64encode(b"<svg/>").decode()
    with pytest.raises(ValidationError):
        validate_screenshot(svg)
    fake_png = "data:image/png;base64," + base64.b64encode(b"<html>nope</html>").decode()
    with pytest.raises(ValidationError):
        validate_screenshot(fake_png)
    with pytest.raises(ValidationError):
        validate_screenshot("data:image/png;base64,!!!not-base64!!!")
    assert validate_screenshot(SCREENSHOT) == SCREENSHOT


def test_capture_to_destination_appends_section_instead_of_creating():
    service, writes = make_service()
    destination = uuid4()
    pad, _, fetched = asyncio.run(
        service.capture(
            principal(),
            url="https://example.com/a",
            text="Cleaned page text.",
            title="Article",
            kind="page",
            destination_pad_id=destination,
            idempotency_key="clip-1",
        )
    )
    assert not fetched
    assert writes.calls == []  # no new pad
    _, pad_id, kwargs = writes.append_calls[0]
    assert pad_id == destination
    assert kwargs["markdown"].startswith("## Article")
    assert "Cleaned page text." in kwargs["markdown"]
    assert "Source : https://example.com/a" in kwargs["markdown"]
    assert kwargs["idempotency_key"] == "clip-1"
    assert pad["id"] == str(destination)


def test_capture_rejects_unknown_kind():
    service, _ = make_service()
    with pytest.raises(ValidationError):
        asyncio.run(service.capture(principal(), text="x", kind="video"))


class FakePadQuery:
    async def list_capture_destinations(self, user, limit=100):
        return [
            {
                "id": str(uuid4()),
                "display_name": "Veille",
                "folder": None,
                "updated_at": None,
            }
        ]


def test_destinations_endpoint_titles_only_for_capture_token():
    client, _ = make_client(("capture:write",))
    client.app.dependency_overrides[get_pad_query_service] = lambda: FakePadQuery()
    response = client.get("/api/v1/capture/destinations")
    assert response.status_code == 200
    (entry,) = response.json()
    assert set(entry) == {"id", "display_name", "folder", "updated_at"}
    assert entry["display_name"] == "Veille"


def test_destinations_endpoint_rejects_pads_read_token():
    client, _ = make_client(("pads:read",))
    client.app.dependency_overrides[get_pad_query_service] = lambda: FakePadQuery()
    response = client.get("/api/v1/capture/destinations")
    assert response.status_code == 403
    assert response.json()["detail"]["required_scope"] == "capture:write"


def test_capture_endpoint_accepts_destination_and_screenshot():
    client, writes = make_client(("capture:write",))
    destination = str(uuid4())
    response = client.post(
        "/api/v1/capture",
        json={
            "url": "https://example.com/p",
            "title": "P",
            "kind": "screenshot",
            "screenshot": SCREENSHOT,
            "destination_pad_id": destination,
        },
    )
    assert response.status_code == 201
    assert response.json()["pad"]["id"] == destination
    assert len(writes.append_calls) == 1


def test_share_target_never_fetches_and_preserves_provenance():
    async def forbidden(url):
        pytest.fail("unexpected fetch")

    service, writes = make_service(forbidden)
    asyncio.run(service.capture(principal(), source="share-target",
                                url="https://EXAMPLE.org:443/a", folder="Tests"))
    actor, values = writes.calls[0]
    assert actor.id == USER_ID
    assert values["source_type"] == "share-target"
    assert values["content"] == values["source_url"] == "https://example.org/a"
    assert values["folder"] == "Tests"


@pytest.mark.parametrize("extra", [
    {"url": "javascript:alert(1)"}, {"url": "data:,x"}, {"url": "https://"},
    {"url": "https://example.org/" + "x" * 2048}, {"title": "x" * 101},
    {"text": "x" * 4001}, {"text": "data:image/png;base64,abc"},
    {"destination_pad_id": str(uuid4())}, {"screenshot": "bad"},
])
def test_share_target_rejects_invalid_input(extra):
    client, writes = make_client(("capture:write",))
    response = client.post("/api/v1/capture", json={"source": "share-target", "text": "test", **extra})
    assert response.status_code in (400, 422)
    assert not writes.calls and not writes.append_calls


def test_share_target_requires_auth_and_scope(monkeypatch):
    from api.v1.router import get_session
    from fastapi import HTTPException

    async def logged_out(request):
        raise HTTPException(status_code=401, detail="No session")

    monkeypatch.setattr("api.v1.router.require_auth", logged_out)

    client, writes = make_client(("pads:read",))
    payload = {"source": "share-target", "text": "test"}
    assert client.post("/api/v1/capture", json=payload).status_code == 403
    del client.app.dependency_overrides[require_v1_auth]
    client.app.dependency_overrides[get_session] = lambda: None
    assert client.post("/api/v1/capture", json=payload).status_code == 401
    assert not writes.calls


def test_share_target_builds_dated_private_pad_for_current_user(monkeypatch):
    from datetime import datetime, timezone
    from unittest.mock import AsyncMock, Mock

    from application.pad_writes import PadWriteService

    session = Mock()
    monkeypatch.setattr("application.workspaces.resolve_creation_workspace", AsyncMock(return_value=uuid4()))
    # Inspect the real row at the database boundary without persisting it.
    class StopBeforeWrite(Exception):
        pass

    session.flush = AsyncMock(side_effect=StopBeforeWrite)
    # Tag rules (#491) query on creation: no rules in this unit test.
    _empty = Mock(); _empty.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=_empty)
    service = CaptureService(PadWriteService(session))
    start = datetime.now(timezone.utc)
    with pytest.raises(StopBeforeWrite):
        asyncio.run(service.capture(Principal(id=USER_ID), source="share-target",
                                    text="Note https://EXAMPLE.org:443/test"))
    row = session.add.call_args.args[0]
    assert row.owner_id == USER_ID and row.sharing_policy == "private"
    assert row.source_type == "share-target"
    assert row.source_url == "https://example.org/test"
    assert start <= row.ingested_at <= datetime.now(timezone.utc)
