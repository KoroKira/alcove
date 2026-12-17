"""The Coder workspace integration is optional for an Alcove deployment."""

import logging
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dependencies import get_optional_coder_api, require_auth
from routers.workspace_router import workspace_router


def test_coder_api_dependency_is_disabled_without_credentials(monkeypatch):
    monkeypatch.delenv("CODER_API_KEY", raising=False)
    monkeypatch.delenv("CODER_URL", raising=False)

    assert get_optional_coder_api() is None


def test_workspace_routes_report_optional_integration_as_unavailable(monkeypatch):
    app = FastAPI()
    app.include_router(workspace_router, prefix="/api/workspace")
    app.dependency_overrides[get_optional_coder_api] = lambda: None
    app.dependency_overrides[require_auth] = lambda: object()

    client = TestClient(app)
    responses = [
        client.get("/api/workspace/state"),
        client.post("/api/workspace/start"),
        client.post("/api/workspace/stop"),
    ]

    for response in responses:
        assert response.status_code == 503
        assert response.json()["detail"] == {
            "code": "workspace_integration_disabled",
            "message": "Workspace management is not configured on this Alcove instance.",
        }


class _FakeCoderApi:
    def __init__(self, coder_user, workspace=None):
        self._coder_user = coder_user
        self._workspace = workspace

    def get_user_by_email(self, email):
        return self._coder_user

    def get_workspace_status_for_user(self, username):
        return self._workspace


def _client_with_coder(coder_api):
    app = FastAPI()
    app.include_router(workspace_router, prefix="/api/workspace")
    app.dependency_overrides[get_optional_coder_api] = lambda: coder_api
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(
        id="user-123", email="someone@example.test"
    )
    return TestClient(app)


def test_coder_user_missing_is_404_without_leaking_identity(caplog):
    client = _client_with_coder(_FakeCoderApi(coder_user=None))

    with caplog.at_level(logging.WARNING, logger="routers.workspace_router"):
        response = client.get("/api/workspace/state")

    assert response.status_code == 404
    assert response.json()["detail"] == "Coder user not found"
    assert "someone@example.test" not in response.text
    assert "someone@example.test" not in caplog.text
    assert "{user.email}" not in caplog.text
    assert "user-123" in caplog.text


def test_coder_workspace_missing_is_404_without_leaking_identity(caplog):
    client = _client_with_coder(
        _FakeCoderApi(coder_user={"username": "someone"}, workspace=None)
    )

    with caplog.at_level(logging.WARNING, logger="routers.workspace_router"):
        response = client.get("/api/workspace/state")

    assert response.status_code == 404
    assert response.json()["detail"] == "Coder workspace not found"
    assert "someone@example.test" not in response.text
    assert "{user.email}" not in caplog.text
    assert "user-123" in caplog.text


def test_app_config_reports_coder_enabled_without_leaking_the_key(monkeypatch):
    """The frontend gates /api/workspace/state on coderEnabled, so the flag
    must mirror get_optional_coder_api exactly and never carry the key."""
    import asyncio

    from routers.app_router import get_app_config

    monkeypatch.delenv("CODER_URL", raising=False)
    monkeypatch.delenv("CODER_API_KEY", raising=False)
    assert asyncio.run(get_app_config())["coderEnabled"] is False

    # URL alone is not enough: the integration stays disabled server-side.
    monkeypatch.setenv("CODER_URL", "https://coder.example.test")
    assert asyncio.run(get_app_config())["coderEnabled"] is False

    monkeypatch.setenv("CODER_API_KEY", "test-only-key-value")
    config = asyncio.run(get_app_config())
    assert config["coderEnabled"] is True
    assert "test-only-key-value" not in str(config)


def test_app_config_reports_ollama_disabled_in_demo_mode(monkeypatch):
    """The public demo runs no Ollama by design, so the frontend gates its
    /api/ai/ollama/api/tags polling on ollamaEnabled; without the gate every
    demo visitor generated a 503 every 30 s (monitoring anomaly
    2026-12-17). Outside demo mode polling stays on: a proxy 503 there is a
    real signal that the operator Ollama is down."""
    import asyncio

    from routers.app_router import get_app_config

    monkeypatch.delenv("ALCOVE_DEMO_MODE", raising=False)
    config = asyncio.run(get_app_config())
    assert config["demoMode"] is False
    assert config["ollamaEnabled"] is True

    monkeypatch.setenv("ALCOVE_DEMO_MODE", "true")
    config = asyncio.run(get_app_config())
    assert config["demoMode"] is True
    assert config["ollamaEnabled"] is False
