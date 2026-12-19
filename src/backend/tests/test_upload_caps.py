"""Upload size caps (issue #109): streaming endpoint reads + ASGI guard
that aborts before Starlette finishes spooling the multipart body."""
import asyncio

import pytest
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.testclient import TestClient

from routers.ingest_router import _read_upload_capped
from services.upload_cap import IngestUploadCapMiddleware


class FakeUpload:
    def __init__(self, data: bytes, size=None):
        self.data = data
        self.size = size
        self.pos = 0

    async def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = len(self.data) - self.pos
        chunk = self.data[self.pos:self.pos + n]
        self.pos += len(chunk)
        return chunk


def test_read_upload_capped_under_cap():
    data = asyncio.run(_read_upload_capped(FakeUpload(b"abc" * 1000), 10_000))
    assert data == b"abc" * 1000


def test_read_upload_capped_aborts_early_past_cap():
    upload = FakeUpload(b"x" * 10_000_000)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(_read_upload_capped(upload, 100_000))
    assert exc.value.status_code == 413
    # Stopped after crossing the cap, did not read the whole 10 MB.
    assert upload.pos <= 100_000 + 1024 * 1024
    assert upload.pos < len(upload.data)


def test_read_upload_capped_size_precheck_reads_nothing():
    upload = FakeUpload(b"x" * 1000, size=50_000_000)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(_read_upload_capped(upload, 100_000))
    assert exc.value.status_code == 413
    assert upload.pos == 0


# ── ASGI middleware ──────────────────────────────────────────────────────────

def run_asgi(middleware, scope, chunks):
    sent = []
    queue = list(chunks)

    async def receive():
        if queue:
            body = queue.pop(0)
            return {"type": "http.request", "body": body, "more_body": bool(queue)}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(middleware(scope, receive, send))
    return sent


def scope_for(path, method="POST", content_length=None):
    headers = []
    if content_length is not None:
        headers.append((b"content-length", str(content_length).encode()))
    return {"type": "http", "method": method, "path": path, "headers": headers}


def test_middleware_rejects_declared_content_length_without_calling_app():
    called = []

    async def app(scope, receive, send):
        called.append(True)

    middleware = IngestUploadCapMiddleware(app, caps={"/api/ingest/file": 1000})
    sent = run_asgi(
        middleware,
        scope_for("/api/ingest/file", content_length=50_000_000),
        [b"x" * 100],
    )
    assert called == []
    assert sent[0]["status"] == 413


def test_middleware_aborts_mid_stream_past_cap():
    received = []

    async def app(scope, receive, send):
        while True:
            message = await receive()
            received.append(message.get("body", b""))
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = IngestUploadCapMiddleware(app, caps={"/api/ingest/pdf": 1000})
    sent = run_asgi(
        middleware,
        scope_for("/api/ingest/pdf"),
        [b"x" * 600, b"x" * 600, b"x" * 600],
    )
    assert sent[0]["status"] == 413
    assert sum(len(c) for c in received) <= 1000  # third chunk never forwarded


def test_middleware_passes_under_cap_and_other_routes():
    seen = {}

    async def app(scope, receive, send):
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        seen[scope["path"]] = body
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = IngestUploadCapMiddleware(
        app, caps={"/api/ingest/file": 1000}, default_cap=0
    )
    sent = run_asgi(middleware, scope_for("/api/ingest/file"), [b"a" * 500, b"b" * 500])
    assert sent[0]["status"] == 200
    assert seen["/api/ingest/file"] == b"a" * 500 + b"b" * 500

    # Default tier disabled: other routes pass untouched.
    sent = run_asgi(middleware, scope_for("/api/pads"), [b"x" * 5000])
    assert sent[0]["status"] == 200
    assert len(seen["/api/pads"]) == 5000


def test_middleware_with_real_fastapi_upload():
    app = FastAPI()

    @app.post("/api/ingest/file")
    async def upload(file: UploadFile = File(...)):
        data = await file.read()
        return {"size": len(data)}

    app.add_middleware(
        IngestUploadCapMiddleware, caps={"/api/ingest/file": 10_000}
    )
    client = TestClient(app, raise_server_exceptions=False)

    small = client.post(
        "/api/ingest/file", files={"file": ("a.txt", b"hello", "text/plain")}
    )
    assert small.status_code == 200
    assert small.json() == {"size": 5}

    big = client.post(
        "/api/ingest/file",
        files={"file": ("big.bin", b"x" * 200_000, "application/octet-stream")},
    )
    assert big.status_code == 413
    assert big.json() == {"detail": "Fichier trop volumineux"}


# ── Lot E: coherent media default + concurrent-upload bound ─────────────────

def test_media_default_cap_is_2gib_everywhere(monkeypatch):
    from services.upload_cap import (
        DEFAULT_MEDIA_MAX_MB,
        ingest_upload_caps,
        ingest_upload_concurrency,
    )

    monkeypatch.delenv("MEDIA_MAX_MB", raising=False)
    assert DEFAULT_MEDIA_MAX_MB == 2048
    caps = ingest_upload_caps()
    assert caps["/api/ingest/media/transcribe"] == 2048 * 1024 * 1024 + 1024 * 1024
    assert ingest_upload_concurrency()["/api/ingest/media/transcribe"] == 2


def test_middleware_concurrent_uploads_429_before_spool():
    import asyncio as _asyncio

    started = []
    release = {}

    async def app(scope, receive, send):
        started.append(scope["path"])
        await release["event"].wait()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = IngestUploadCapMiddleware(
        app,
        caps={"/api/ingest/media/transcribe": 10_000},
        concurrency={"/api/ingest/media/transcribe": 1},
    )

    async def call():
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"x", "more_body": False}

        async def send(message):
            sent.append(message)

        await middleware(
            scope_for("/api/ingest/media/transcribe"), receive, send
        )
        return sent

    async def scenario():
        release["event"] = _asyncio.Event()
        first = _asyncio.ensure_future(call())
        await _asyncio.sleep(0.05)
        assert len(started) == 1
        # Second concurrent upload: refused up front, app never runs.
        second = await call()
        assert second[0]["status"] == 429
        assert len(started) == 1
        release["event"].set()
        assert (await first)[0]["status"] == 200
        # Slot freed: a later upload passes again.
        third = await call()
        assert third[0]["status"] == 200
        assert len(started) == 2

    _asyncio.run(scenario())
