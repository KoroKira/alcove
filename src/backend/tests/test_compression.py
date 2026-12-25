"""Origin compression (perf lots 2026-12-19/20).

Self-hosted instances have no edge to compress for them: API JSON
is gzipped by ApiGzipMiddleware, static text files are served from
build-time .br/.gz variants by FrontendStaticFiles, with
Accept-Encoding qvalues honoured (q=0 refuses an encoding).
"""

import gzip
import json
import os

from fastapi import FastAPI
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.testclient import TestClient

from services.compression import ApiGzipMiddleware


def make_client() -> TestClient:
    app = FastAPI()
    app.add_middleware(ApiGzipMiddleware)

    @app.get("/api/big")
    async def big():
        return JSONResponse({"pads": [{"id": str(i), "title": "x" * 40} for i in range(200)]})

    @app.get("/api/small")
    async def small():
        return {"ok": True}

    @app.get("/api/stream")
    async def stream():
        async def gen():
            yield "data: hello\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.get("/api/ndjson")
    async def ndjson():
        async def gen():
            yield json.dumps({"chunk": "x" * 5000}) + "\n"

        return StreamingResponse(gen(), media_type="application/x-ndjson")

    @app.get("/other/big")
    async def other():
        return JSONResponse({"pads": [{"id": str(i)} for i in range(500)]})

    return TestClient(app, raise_server_exceptions=False)


def test_api_json_gzipped_when_accepted():
    client = make_client()
    # httpx decodes gzip transparently; ask raw via a manual request
    # through the transport to see the wire headers.
    response = client.get("/api/big", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers.get("content-encoding") == "gzip"
    assert "accept-encoding" in response.headers.get("vary", "").lower()
    assert len(response.json()["pads"]) == 200


def test_api_json_identity_without_accept_encoding():
    client = make_client()
    response = client.get("/api/big", headers={"Accept-Encoding": "identity"})
    assert response.headers.get("content-encoding") is None
    assert len(response.json()["pads"]) == 200


def test_small_api_json_not_compressed():
    client = make_client()
    response = client.get("/api/small", headers={"Accept-Encoding": "gzip"})
    assert response.headers.get("content-encoding") is None


def test_sse_and_ndjson_never_compressed():
    client = make_client()
    for path in ("/api/stream", "/api/ndjson"):
        response = client.get(path, headers={"Accept-Encoding": "gzip"})
        assert response.headers.get("content-encoding") is None, path


def test_non_api_paths_not_compressed():
    client = make_client()
    response = client.get("/other/big", headers={"Accept-Encoding": "gzip"})
    assert response.headers.get("content-encoding") is None


def test_static_gz_variant_served(tmp_path):
    from main import FrontendStaticFiles

    assets = tmp_path / "assets"
    assets.mkdir()
    js = assets / "index-AbCd1234.js"
    payload = b"console.log('alcove');" * 200
    js.write_bytes(payload)
    (assets / "index-AbCd1234.js.gz").write_bytes(gzip.compress(payload, mtime=0))

    app = FastAPI()
    app.mount("/assets", FrontendStaticFiles(directory=str(assets)), name="assets")
    client = TestClient(app, raise_server_exceptions=False)

    gz = client.get("/assets/index-AbCd1234.js", headers={"Accept-Encoding": "gzip"})
    assert gz.status_code == 200
    assert gz.headers.get("content-encoding") == "gzip"
    assert "immutable" in gz.headers.get("cache-control", "")
    assert gz.content == payload  # httpx decoded the variant

    identity = client.get(
        "/assets/index-AbCd1234.js", headers={"Accept-Encoding": "identity"}
    )
    assert identity.headers.get("content-encoding") is None
    assert identity.content == payload

    # Range requests keep the identity file (a gzipped partial body
    # would corrupt the range semantics).
    ranged = client.get(
        "/assets/index-AbCd1234.js",
        headers={"Accept-Encoding": "gzip", "Range": "bytes=0-9"},
    )
    assert ranged.headers.get("content-encoding") is None
    assert ranged.content == payload[:10]


def test_static_without_gz_sibling_falls_back(tmp_path):
    from main import FrontendStaticFiles

    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "plain-AbCd1234.js").write_bytes(b"x" * 5000)
    app = FastAPI()
    app.mount("/assets", FrontendStaticFiles(directory=str(assets)), name="assets")
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/assets/plain-AbCd1234.js", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers.get("content-encoding") is None
    assert os.path.basename(str(assets)) == "assets"


def test_static_gz_conditional_request_returns_304(tmp_path):
    """Regression 2026-12-20: a conditional request for the .gz variant
    (If-None-Match with the gzip ETag, exactly what the service-worker
    precache sends when revalidating shell assets) answered 500
    (ImportError: NotModifiedResponse does not live in
    starlette.responses), so the new worker never installed and
    installed PWAs kept running the previous build."""
    from main import FrontendStaticFiles

    assets = tmp_path / "assets"
    assets.mkdir()
    js = assets / "index-AbCd1234.js"
    payload = b"console.log('alcove');" * 200
    js.write_bytes(payload)
    (assets / "index-AbCd1234.js.gz").write_bytes(gzip.compress(payload, mtime=0))

    app = FastAPI()
    app.mount("/assets", FrontendStaticFiles(directory=str(assets)), name="assets")
    client = TestClient(app, raise_server_exceptions=False)

    first = client.get(
        "/assets/index-AbCd1234.js", headers={"Accept-Encoding": "gzip"}
    )
    assert first.status_code == 200
    etag = first.headers.get("etag")
    assert etag

    revalidated = client.get(
        "/assets/index-AbCd1234.js",
        headers={"Accept-Encoding": "gzip", "If-None-Match": etag},
    )
    assert revalidated.status_code == 304
    assert revalidated.content == b""
    assert revalidated.headers.get("content-encoding") == "gzip"
    assert "immutable" in revalidated.headers.get("cache-control", "")
    assert "accept-encoding" in revalidated.headers.get("vary", "").lower()


def _static_client(tmp_path, *, with_br=True, with_gz=True):
    """FrontendStaticFiles over one JS asset with fake .br/.gz siblings.

    The .br body is a marker, not real brotli: httpx would fail to
    decode it, so br tests assert headers + raw marker via a manual
    transport read (client.get with Accept-Encoding br returns the
    marker bytes untouched only if httpx cannot decode — it raises
    instead). Use ``_wire_get`` below for wire-level assertions.
    """
    from main import FrontendStaticFiles

    assets = tmp_path / "assets"
    assets.mkdir(exist_ok=True)
    js = assets / "index-AbCd1234.js"
    payload = b"console.log('alcove');" * 200
    js.write_bytes(payload)
    if with_gz:
        (assets / "index-AbCd1234.js.gz").write_bytes(
            gzip.compress(payload, mtime=0)
        )
    if with_br:
        # Real brotli bytes are not needed to test negotiation; the
        # marker proves which sibling was served. Tests read it via
        # the ASGI transport without content decoding.
        (assets / "index-AbCd1234.js.br").write_bytes(b"BR-MARKER")
    app = FastAPI()
    app.mount("/assets", FrontendStaticFiles(directory=str(assets)), name="assets")
    return TestClient(app, raise_server_exceptions=False), payload


def _wire_get(client, path, headers):
    """GET returning (status, headers, raw body) with no decoding."""
    import asyncio

    from httpx import ASGITransport, AsyncClient

    async def run():
        transport = ASGITransport(app=client.app)
        async with AsyncClient(
            transport=transport, base_url="http://test"
        ) as async_client:
            # stream() + aiter_raw avoids httpx content decoding.
            async with async_client.stream(
                "GET", path, headers=headers
            ) as response:
                body = b"".join([chunk async for chunk in response.aiter_raw()])
                return response.status_code, response.headers, body

    return asyncio.run(run())


def test_static_brotli_preferred_over_gzip(tmp_path):
    client, _payload = _static_client(tmp_path)
    status, headers, body = _wire_get(
        client, "/assets/index-AbCd1234.js",
        {"Accept-Encoding": "gzip, deflate, br"},
    )
    assert status == 200
    assert headers.get("content-encoding") == "br"
    assert body == b"BR-MARKER"
    assert "immutable" in headers.get("cache-control", "")
    assert "accept-encoding" in headers.get("vary", "").lower()


def test_static_qvalues_respected(tmp_path):
    client, payload = _static_client(tmp_path)
    # Explicit refusal of brotli: gzip must win even though a .br
    # sibling exists (the pre-2026-12-20 parser ignored q=0).
    status, headers, _body = _wire_get(
        client, "/assets/index-AbCd1234.js",
        {"Accept-Encoding": "br;q=0, gzip"},
    )
    assert status == 200
    assert headers.get("content-encoding") == "gzip"
    # Higher qvalue wins over server preference.
    _s, headers, _b = _wire_get(
        client, "/assets/index-AbCd1234.js",
        {"Accept-Encoding": "br;q=0.5, gzip;q=1.0"},
    )
    assert headers.get("content-encoding") == "gzip"
    # Wildcard allows brotli; explicit q=0 still beats the wildcard.
    _s, headers, body = _wire_get(
        client, "/assets/index-AbCd1234.js", {"Accept-Encoding": "*"}
    )
    assert headers.get("content-encoding") == "br"
    assert body == b"BR-MARKER"
    _s, headers, _b = _wire_get(
        client, "/assets/index-AbCd1234.js",
        {"Accept-Encoding": "br;q=0, *;q=0.5"},
    )
    assert headers.get("content-encoding") == "gzip"
    # Everything refused: identity.
    _s, headers, body = _wire_get(
        client, "/assets/index-AbCd1234.js",
        {"Accept-Encoding": "br;q=0, gzip;q=0"},
    )
    assert headers.get("content-encoding") is None
    assert body == payload


def test_static_brotli_without_sibling_falls_back_to_gzip(tmp_path):
    client, _payload = _static_client(tmp_path, with_br=False)
    _s, headers, _b = _wire_get(
        client, "/assets/index-AbCd1234.js",
        {"Accept-Encoding": "br, gzip"},
    )
    assert headers.get("content-encoding") == "gzip"


def test_static_brotli_conditional_request_returns_304(tmp_path):
    client, _payload = _static_client(tmp_path)
    _s, headers, _b = _wire_get(
        client, "/assets/index-AbCd1234.js", {"Accept-Encoding": "br"}
    )
    etag = headers.get("etag")
    assert etag
    status, headers, body = _wire_get(
        client, "/assets/index-AbCd1234.js",
        {"Accept-Encoding": "br", "If-None-Match": etag},
    )
    assert status == 304
    assert body == b""
    assert headers.get("content-encoding") == "br"
    assert "immutable" in headers.get("cache-control", "")


def test_accepts_gzip_honours_q_zero():
    from services.compression import accepts_gzip, preferred_static_encodings

    assert accepts_gzip([(b"accept-encoding", b"gzip")])
    assert not accepts_gzip([(b"accept-encoding", b"gzip;q=0")])
    assert not accepts_gzip([(b"accept-encoding", b"gzip;q=0, *;q=1")])
    assert accepts_gzip([(b"accept-encoding", b"*")])
    assert not accepts_gzip([(b"accept-encoding", b"identity")])
    assert not accepts_gzip([])
    assert preferred_static_encodings(
        [(b"accept-encoding", b"gzip, br")]
    ) == [b"br", b"gzip"]
    assert preferred_static_encodings(
        [(b"accept-encoding", b"br;q=0.2, gzip;q=0.9")]
    ) == [b"gzip", b"br"]


def test_api_json_not_gzipped_when_q_zero():
    client = make_client()
    response = client.get(
        "/api/big", headers={"Accept-Encoding": "gzip;q=0, br"}
    )
    assert response.headers.get("content-encoding") is None
    assert len(response.json()["pads"]) == 200
