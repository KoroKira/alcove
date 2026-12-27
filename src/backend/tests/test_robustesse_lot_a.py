"""Lot A robustesse: JWKS singleton/non-blocking, global body cap,
legacy pad size cap, chat/quiz bounds, ollama pre-body check, KNN
clamp + 768-dim + bounded streamed fallback."""
import asyncio
import json
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

import domain.session as session_module
from domain.session import Session

OIDC_CONFIG = {
    "server_url": "https://auth.example.org",
    "realm": "alcove",
    "client_id": "alcove",
    "client_secret": "test-secret",
    "redirect_uri": "https://app.example.org/api/auth/callback",
}


def _token(private_key, **overrides):
    now = int(time.time())
    claims = {
        "sub": str(uuid4()),
        "aud": "alcove",
        "iss": "https://auth.example.org/realms/alcove",
        "iat": now,
        "exp": now + 300,
    }
    claims.update(overrides)
    return jwt.encode(claims, private_key, algorithm="RS256")


# ── 1. JWKS singleton, timeout, non-blocking, exp without re-verify ──

def test_jwks_client_is_process_singleton_with_2s_timeout(monkeypatch):
    created = []

    class FakeClient:
        def __init__(self, uri, **kwargs):
            created.append((uri, kwargs))

    monkeypatch.setattr(session_module, "PyJWKClient", FakeClient)
    monkeypatch.setattr(session_module, "_JWKS_CLIENTS", {})
    first = Session(redis_client=None, oidc_config=OIDC_CONFIG)
    second = Session(redis_client=None, oidc_config=OIDC_CONFIG)
    assert first._get_jwks_client() is second._get_jwks_client()
    assert len(created) == 1
    uri, kwargs = created[0]
    assert uri.endswith("/realms/alcove/protocol/openid-connect/certs")
    assert kwargs["timeout"] == 2.0
    assert kwargs["cache_keys"] is True
    assert kwargs["lifespan"] >= 300


def test_verify_token_looks_up_signing_key_off_event_loop():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    session = Session(redis_client=None, oidc_config=OIDC_CONFIG)
    lookup_threads = []

    def fake_client():
        def get_signing_key_from_jwt(_token):
            lookup_threads.append(threading.get_ident())
            return SimpleNamespace(key=private_key.public_key())
        return SimpleNamespace(get_signing_key_from_jwt=get_signing_key_from_jwt)

    session._get_jwks_client = fake_client
    claims = asyncio.run(session.verify_token(_token(private_key)))
    assert claims["aud"] == "alcove"
    assert lookup_threads and lookup_threads[0] != threading.get_ident()


def test_is_token_expired_reads_exp_without_jwks_or_signature():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    session = Session(redis_client=None, oidc_config=OIDC_CONFIG)

    def forbidden():
        raise AssertionError("JWKS must not be consulted for the exp hint")

    session._get_jwks_client = forbidden
    # Forged signature, far-future exp: refresh hint says "not expired";
    # the single real verification in UserSession.create rejects it.
    forged = _token(other_key)
    assert session.is_token_expired({"access_token": forged}) is False
    expired = _token(private_key, exp=int(time.time()) - 10)
    assert session.is_token_expired({"access_token": expired}) is True
    assert session.is_token_expired({"access_token": "not-a-jwt"}) is True
    assert session.is_token_expired({}) is True
    assert session.is_token_expired({"dev_session": True}) is False


def test_user_session_create_verifies_exactly_once():
    from dependencies import UserSession

    calls = []

    class FakeDomain:
        async def verify_token(self, token):
            calls.append(token)
            return {"sub": str(uuid4()), "preferred_username": "guilhem"}

        def verify_token_sync(self, token):  # pragma: no cover
            raise AssertionError("sync verification must not run")

    user = asyncio.run(UserSession.create("tok", {}, FakeDomain()))
    assert calls == ["tok"]
    assert user.username == "guilhem"


# ── 2. Global body cap + upload exceptions ───────────────────────────

def _cap_client(**middleware_kwargs):
    from services.upload_cap import RequestBodyCapMiddleware

    app = FastAPI()

    @app.post("/api/anything")
    async def anything(payload: dict):
        return {"keys": sorted(payload)}

    @app.put("/api/anything")
    async def anything_put(payload: dict):
        return {"keys": sorted(payload)}

    @app.get("/api/anything")
    async def anything_get():
        return {"ok": True}

    @app.post("/api/ingest/file")
    async def upload(payload: dict):
        return {"ok": True}

    app.add_middleware(RequestBodyCapMiddleware, **middleware_kwargs)
    return TestClient(app, raise_server_exceptions=False)


def test_global_body_cap_413_and_upload_exception():
    client = _cap_client(caps={"/api/ingest/file": 10_000}, default_cap=1000)
    big = {"data": "x" * 5000}
    assert client.post("/api/anything", json=big).status_code == 413
    assert client.put("/api/anything", json=big).status_code == 413
    assert client.post("/api/anything", json={"a": 1}).status_code == 200
    # Upload exception: its own (larger) cap applies, still capped.
    assert client.post("/api/ingest/file", json=big).status_code == 200
    huge = {"data": "x" * 50_000}
    resp = client.post("/api/ingest/file", json=huge)
    assert resp.status_code == 413
    assert resp.json() == {"detail": "Fichier trop volumineux"}
    assert client.get("/api/anything").status_code == 200


def test_global_body_cap_default_is_4_mib(monkeypatch):
    from services.upload_cap import default_request_cap

    monkeypatch.delenv("ALCOVE_MAX_REQUEST_BYTES", raising=False)
    assert default_request_cap() == 4 * 1024 * 1024
    monkeypatch.setenv("ALCOVE_MAX_REQUEST_BYTES", "0")
    assert default_request_cap() == 0


# ── 2b. Legacy pad writes capped at MAX_DATA_BYTES ───────────────────

def test_legacy_pad_size_cap_and_no_growth_rule():
    from application.pad_writes import MAX_DATA_BYTES
    from routers.pad_router import _enforce_legacy_pad_size

    _enforce_legacy_pad_size({"content": "petit"})
    oversized = {"content": "x" * (MAX_DATA_BYTES + 1)}
    with pytest.raises(HTTPException) as exc:
        _enforce_legacy_pad_size(oversized)
    assert exc.value.status_code == 413
    # Already-oversized pad: same size / shrink stays editable, growth 413.
    _enforce_legacy_pad_size(oversized, existing_data=oversized)
    with pytest.raises(HTTPException):
        _enforce_legacy_pad_size(
            {"content": "x" * (MAX_DATA_BYTES + 100)}, existing_data=oversized
        )


# ── 2c. Chat / quiz bounds + quiz dedup ──────────────────────────────

def test_chat_conversation_bounds():
    from routers.ai.chat import ConvCreate, ConvMessage

    with pytest.raises(ValidationError):
        ConvMessage(role="user", content="x" * 200_001)
    with pytest.raises(ValidationError):
        ConvCreate(messages=[{"role": "user", "content": "a"}] * 1001)
    with pytest.raises(ValidationError):
        ConvCreate(title="t" * 501)
    ConvCreate(messages=[{"role": "user", "content": "bonjour"}])


def test_quiz_bounds_and_dedup_single_query():
    from routers.ai.generation import (
        QuizCollectRequest,
        QuizExtractRequest,
        _owned_document_pads,
    )

    with pytest.raises(ValidationError):
        QuizExtractRequest(pad_ids=[str(uuid4())] * 51)
    with pytest.raises(ValidationError):
        QuizCollectRequest(pad_ids=[str(uuid4())] * 51)

    owner = uuid4()
    pad_a, pad_b = uuid4(), uuid4()
    rows = [
        SimpleNamespace(id=pad_a, owner_id=owner, pad_type="document"),
        SimpleNamespace(id=pad_b, owner_id=owner, pad_type="document"),
    ]
    queries = []

    class FakeResult:
        def scalars(self):
            return self

        def all(self):
            return rows

    class FakeSession:
        async def execute(self, stmt):
            queries.append(stmt)
            return FakeResult()

    resolved = asyncio.run(_owned_document_pads(
        FakeSession(), owner,
        [str(pad_b), str(pad_a), str(pad_b), "not-a-uuid", str(pad_a)],
    ))
    assert [r.id for r in resolved] == [pad_b, pad_a]  # order kept, deduped
    assert len(queries) == 1


# ── 2d. Ollama proxy: check before body ──────────────────────────────

def test_ollama_content_length_checked_before_reading_body(monkeypatch):
    import routers.ai.ollama_proxy as proxy

    monkeypatch.setattr(proxy, "AI_MAX_REQUEST_BYTES", 100)
    read = []

    class FakeRequest:
        headers = {"content-length": "5000"}

        async def stream(self):  # pragma: no cover - must not be consumed
            read.append(True)
            yield b"x" * 5000

    with pytest.raises(HTTPException) as exc:
        asyncio.run(proxy._read_body_capped(FakeRequest()))
    assert exc.value.status_code == 413
    assert read == []


def test_ollama_streamed_body_aborts_past_cap(monkeypatch):
    import routers.ai.ollama_proxy as proxy

    monkeypatch.setattr(proxy, "AI_MAX_REQUEST_BYTES", 100)

    class FakeRequest:
        headers = {}

        async def stream(self):
            yield b"x" * 60
            yield b"x" * 60
            yield b"x" * 60  # pragma: no cover - aborted before this

    with pytest.raises(HTTPException) as exc:
        asyncio.run(proxy._read_body_capped(FakeRequest()))
    assert exc.value.status_code == 413


def test_ollama_embed_items_bounded(monkeypatch):
    import routers.ai.ollama_proxy as proxy

    monkeypatch.setattr(proxy, "AI_MAX_EMBED_ITEMS", 2)
    with pytest.raises(HTTPException) as exc:
        proxy._validated_payload(b'{"input":["a","b","c"]}', "/api/embed")
    assert exc.value.status_code == 413


# ── 3. KNN clamp, 768 strict, bounded streamed fallback ──────────────

def test_knn_request_requires_exactly_768_dims():
    from routers.ai.rag import KnnRequest

    KnnRequest(query_embedding=[0.0] * 768)
    for bad in ([0.0] * 767, [0.0] * 769, [1.0, 0.0], []):
        with pytest.raises(ValidationError):
            KnnRequest(query_embedding=bad)


def test_knn_top_k_clamped_1_to_50():
    from routers.ai.rag import _clamp_knn_top_k

    assert _clamp_knn_top_k(0) == 1
    assert _clamp_knn_top_k(-10) == 1
    assert _clamp_knn_top_k(5) == 5
    assert _clamp_knn_top_k(50) == 50
    assert _clamp_knn_top_k(10_000) == 50


def test_knn_fallback_streamed_bounded_and_never_loads_all(monkeypatch):
    import routers.ai.rag as rag
    from database.models.embedding_model import PadEmbedding

    owner = uuid4()
    pad_best, pad_other = uuid4(), uuid4()

    def vec(first):
        return [first] + [0.0] * 767

    streamed = [
        SimpleNamespace(pad_id=pad_other, chunk_index=0,
                        embedding_vec=[0.0, 1.0] + [0.0] * 766,
                        display_name="Other"),
        SimpleNamespace(pad_id=pad_best, chunk_index=3,
                        embedding_vec=vec(1.0), display_name="Best"),
        # Wrong-dimension chunk: stored with embedding_vec NULL and
        # skipped, exactly like the pgvector path.
        SimpleNamespace(pad_id=pad_other, chunk_index=1,
                        embedding_vec=None, display_name="Other"),
    ]

    async def fake_stream(cls, session, user_id, scope, batch_size=256):
        for row in streamed:
            yield row

    monkeypatch.setattr(PadEmbedding, "stream_for_owner", classmethod(fake_stream))
    # #26: the unbounded loader is gone for good.
    assert not hasattr(PadEmbedding, "get_all_for_owner")

    class FakeResult:
        def all(self):
            return [SimpleNamespace(pad_id=pad_best, chunk_index=3,
                                    chunk_text="best chunk")]

    class FakeSession:
        async def execute(self, stmt):
            return FakeResult()

    results = asyncio.run(rag._knn_fallback_streamed(
        FakeSession(), owner, None, vec(1.0), top_k=1
    ))
    assert len(results) == 1
    assert results[0]["pad_id"] == str(pad_best)
    assert results[0]["chunk_text"] == "best chunk"
    assert results[0]["score"] == pytest.approx(1.0)


def test_knn_endpoint_uses_pgvector_then_streamed_fallback_on_error(monkeypatch):
    """#26: no flag. pgvector always answers first; a KNN error rolls
    back and degrades to the exact streamed ranking (same scope)."""
    import routers.ai.rag as rag
    from database.models.embedding_model import PadEmbedding

    owner, pad_id, scope = uuid4(), uuid4(), uuid4()
    calls = []

    async def fake_scope(session, user_id, workspace_id):
        return scope

    async def fake_knn(cls, session, user_id, query_vec, limit,
                       workspace_id=None):
        calls.append(("knn", user_id, workspace_id))
        if session.broken:
            raise RuntimeError("pgvector unavailable (simulated)")
        return [SimpleNamespace(pad_id=pad_id, display_name="P",
                                chunk_text="pgvector chunk", score=0.9)]

    async def fake_fallback(session, user_id, scope_arg, query_vec, top_k):
        calls.append(("fallback", user_id, scope_arg))
        return [{"score": 0.8, "pad_id": str(pad_id), "pad_name": "P",
                 "chunk_text": "streamed chunk", "match": "semantic"}]

    class FakeSession:
        def __init__(self, broken):
            self.broken = broken
            self.rollbacks = 0

        async def rollback(self):
            self.rollbacks += 1

    monkeypatch.setattr(rag, "_workspace_scope", fake_scope)
    monkeypatch.setattr(PadEmbedding, "knn", classmethod(fake_knn))
    monkeypatch.setattr(rag, "_knn_fallback_streamed", fake_fallback)
    body = rag.KnnRequest(query_embedding=[1.0] + [0.0] * 767,
                          min_score=0.5)
    user = SimpleNamespace(id=owner)

    healthy = FakeSession(broken=False)
    result = asyncio.run(rag.knn(body, user, healthy))
    assert [r["chunk_text"] for r in result["results"]] == ["pgvector chunk"]
    assert calls == [("knn", owner, scope)]
    assert healthy.rollbacks == 0

    calls.clear()
    broken = FakeSession(broken=True)
    result = asyncio.run(rag.knn(body, user, broken))
    assert [r["chunk_text"] for r in result["results"]] == ["streamed chunk"]
    assert calls == [("knn", owner, scope), ("fallback", owner, scope)]
    assert broken.rollbacks == 1
