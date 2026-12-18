from fastapi import FastAPI
from fastapi.testclient import TestClient

from main import mount_frontend_root_assets


def test_frontend_root_mount_serves_pwa_files_without_shadowing_api(tmp_path):
    (tmp_path / "index.html").write_text("<html></html>")
    (tmp_path / "manifest.webmanifest").write_text('{"name":"Alcove"}')
    (tmp_path / "registerSW.js").write_text("registerSW")
    (tmp_path / "sw.js").write_text("serviceWorker")

    app = FastAPI()

    @app.get("/api/health")
    async def health():
        return {"ok": True}

    mount_frontend_root_assets(app, str(tmp_path))
    client = TestClient(app)

    assert client.get("/manifest.webmanifest").json() == {"name": "Alcove"}
    assert client.get("/registerSW.js").text == "registerSW"
    assert client.get("/sw.js").text == "serviceWorker"
    assert client.get("/sw.js").headers["cache-control"] == "no-store"
    assert client.get("/sw-old-build.js").text == "serviceWorker"
    assert client.get("/sw-old-build.js").headers["cache-control"] == "no-store"
    assert client.get("/api/health").json() == {"ok": True}


def test_head_root_serves_spa_like_get(monkeypatch):
    """HEAD / must not 404 while GET / serves the SPA.

    FastAPI's @app.get does not implicitly add HEAD (unlike plain
    Starlette routes), so a HEAD request fell through to the
    StaticFiles mount at "/" and returned 404 in production
    (405 without a static build).
    Health checks and link unfurlers rely on HEAD.
    """
    from types import SimpleNamespace

    from fastapi.responses import Response

    import main
    from dependencies import optional_auth

    async def fake_serve_index_html(request=None, response=None, pad_id=None):
        return Response(content="<html></html>", media_type="text/html")

    monkeypatch.setattr(main, "serve_index_html", fake_serve_index_html)
    main.app.dependency_overrides[optional_auth] = lambda: SimpleNamespace(id="u")
    try:
        client = TestClient(main.app, raise_server_exceptions=False)
        assert client.get("/").status_code == 200
        head = client.head("/")
        assert head.status_code == 200
        assert head.content == b""
    finally:
        main.app.dependency_overrides.pop(optional_auth, None)


def test_frontend_cache_headers(tmp_path):
    """GraphView incident: hashed assets immutable, shell revalidates.

    Without Cache-Control the shell could be cached by an edge/SW
    and point at a previous build, while hashed chunks were not
    declared immutable.
    """
    (tmp_path / "index.html").write_text("<html></html>")
    (tmp_path / "manifest.webmanifest").write_text('{"name":"Alcove"}')
    (tmp_path / "registerSW.js").write_text("registerSW")
    (tmp_path / "sw.js").write_text("serviceWorker")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "GraphView-CCYVqHob.css").write_text("css")
    (assets / "index-ltn4g_wu.js").write_text("js")
    images = assets / "images"
    images.mkdir()
    (images / "favicon.png").write_text("png")

    app = FastAPI()
    mount_frontend_root_assets(app, str(tmp_path))
    client = TestClient(app)

    assert (
        client.get("/assets/GraphView-CCYVqHob.css").headers["cache-control"]
        == "public, max-age=31536000, immutable"
    )
    assert (
        client.get("/assets/index-ltn4g_wu.js").headers["cache-control"]
        == "public, max-age=31536000, immutable"
    )
    # Non-hashed asset names must not be pinned forever.
    assert client.get("/assets/images/favicon.png").headers["cache-control"] == "no-cache"
    assert client.get("/index.html").headers["cache-control"] == "no-cache"
    assert client.get("/manifest.webmanifest").headers["cache-control"] == "no-cache"
    assert client.get("/registerSW.js").headers["cache-control"] == "no-store"
    assert client.get("/sw.js").headers["cache-control"] == "no-store"


def test_frontend_cache_control_policy():
    from main import frontend_cache_control

    assert frontend_cache_control("/assets/GraphView-CCYVqHob.css") == (
        "public, max-age=31536000, immutable"
    )
    assert frontend_cache_control("/index.html") == "no-cache"
    assert frontend_cache_control("/registerSW.js") == "no-store"
    assert frontend_cache_control("/sw-abc123.js") == "no-store"
    assert frontend_cache_control("/assets/images/favicon.png") == "no-cache"
    assert frontend_cache_control("/favicon.svg") == "no-cache"
