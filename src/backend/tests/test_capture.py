"""Zero-friction capture: POST /api/v1/capture + CaptureService."""

import asyncio
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.router import get_capture_service, require_v1_auth, v1_router
from application.capture import CaptureService, extract_url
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
