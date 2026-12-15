import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from routers.invitations_router import AcceptIn, RequestIn, accept_invitation, hash_token, normalize_email, request_invitation

def test_email_normalized_and_token_hashed():
    assert normalize_email("  Foo@Example.COM ") == "foo@example.com"
    assert hash_token("secret-token") != "secret-token"
    assert len(hash_token("secret-token")) == 64
    with pytest.raises(HTTPException):
        normalize_email("not-an-email")

def test_honeypot_stores_nothing():
    class DB:
        def add(self, x): raise AssertionError("must not store")
    req = SimpleNamespace(headers={}, client=SimpleNamespace(host="1.2.3.4"))
    out = asyncio.run(request_invitation(RequestIn(email="a@b.co", website="spam"), req, DB()))
    assert out["status"] == "received"

def test_expired_or_reused_invitation_refused():
    inv = SimpleNamespace(accepted_at=None, revoked_at=None,
                          expires_at=datetime.now(timezone.utc) - timedelta(days=1), email="a@b.co")
    class DB:
        async def scalar(self, stmt): return inv
    with pytest.raises(HTTPException) as e:
        asyncio.run(accept_invitation(AcceptIn(token="x"*30, password="long-enough-password"), DB()))
    assert e.value.status_code == 400
    inv.expires_at = datetime.now(timezone.utc) + timedelta(days=1)
    inv.accepted_at = datetime.now(timezone.utc)
    with pytest.raises(HTTPException):
        asyncio.run(accept_invitation(AcceptIn(token="x"*30, password="long-enough-password"), DB()))


def test_keycloak_admin_token_requests_kc_admin_api_scope(monkeypatch):
    # Keycloak 26.8.2+ Admin API audience check: without the kc-admin-api
    # scope the service-account token is rejected with 401 despite correct
    # realm-management roles. Guard the explicit scope request.
    import services.keycloak_admin as ka
    seen = {}
    class Resp:
        def __init__(self, code, payload=None, headers=None):
            self.status_code = code; self._payload = payload or {}; self.headers = headers or {}
        def json(self): return self._payload
    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, data=None, headers=None, json=None):
            if url.endswith("/token"):
                seen["token_data"] = data
                return Resp(200, {"access_token": "t"})
            return Resp(201, headers={"location": "http://kc/admin/realms/alcove/users/uid-1"})
    monkeypatch.setattr(ka.httpx, "AsyncClient", FakeClient)
    monkeypatch.setenv("OIDC_SERVER_URL", "http://kc")
    monkeypatch.setenv("KEYCLOAK_ADMIN_CLIENT_ID", "alcove-invites")
    monkeypatch.setenv("KEYCLOAK_ADMIN_CLIENT_SECRET", "test-only")
    uid = asyncio.run(ka.create_user("a@b.co", "password-123", "A B"))
    assert uid == "uid-1"
    assert seen["token_data"]["scope"] == "kc-admin-api"
