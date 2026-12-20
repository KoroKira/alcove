"""Origin compression (perf lot 2026-12-19).

Self-hosted instances have no edge to gzip for them: API JSON is
compressed by ApiGzipMiddleware, static text files are served from
build-time .gz variants by FrontendStaticFiles.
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
