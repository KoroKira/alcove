"""Dummy HTTP requests through the real access dependency and role resolver."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dependencies import Pad, PadStore, get_session, require_auth
from routers.ai.cited_summary import router


def test_studio_source_owner_then_stranger(monkeypatch):
    owner = uuid4()
    pad = SimpleNamespace(id=uuid4(), owner_id=owner, sharing_policy="private",
                          display_name="Secret dummy", pad_type="document",
                          data={"content": "X" * 20001})
    store = AsyncMock(return_value=pad)
    read = AsyncMock(return_value=pad)
    monkeypatch.setattr(PadStore, "get_by_id", store)
    monkeypatch.setattr(Pad, "get_by_id", read)
    result = Mock()
    result.first.return_value = None
    result.scalar_one.return_value = True
    session = SimpleNamespace(execute=AsyncMock(return_value=result))
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(id=owner)
    url = f"/cited-summary/{pad.id}/source"
    with TestClient(app) as client:
        assert client.get(url).json() == {
            "id": str(pad.id), "title": pad.display_name,
            "content": "X" * 20000, "truncated": True,
        }
        store.assert_awaited_once_with(session, pad.id)
        app.dependency_overrides[require_auth] = lambda: SimpleNamespace(id=uuid4())
        denied = client.get(url)
        assert denied.status_code == 403
        assert "Secret" not in denied.text and "XXX" not in denied.text
        read.assert_awaited_once()
