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
