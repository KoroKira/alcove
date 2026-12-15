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
