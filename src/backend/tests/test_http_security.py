"""Issue #105: security headers, API-docs gating and rate limiting.

Audit 2026-12-15 proved: app/demo served no HSTS/CSP/nosniff/frame/
referrer headers, /docs + /redoc + /openapi.json were public (94 paths),
and 80 rapid app/login requests produced zero 429s.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, Response, WebSocket
from fastapi.testclient import TestClient

from services.http_security import SecurityHeadersMiddleware, build_csp
from services.rate_limit import (
    RateLimitMiddleware,
    TokenBucket,
    bucket_for_path,
    client_ip,
    parse_trusted_proxies,
)

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent.parent


def _app(**header_kwargs):
    app = FastAPI()

    @app.get("/")
    async def root():
        return {"ok": True}

    @app.get("/preset")
    async def preset(response: Response):
        response.headers["X-Frame-Options"] = "DENY"
        return {"ok": True}

    app.add_middleware(SecurityHeadersMiddleware, **header_kwargs)
    return TestClient(app)


def test_security_headers_on_every_response():
    resp = _app(frontend_url="https://app.example.org").get(
        "/", headers={"X-Forwarded-Proto": "https"})
    assert resp.status_code == 200
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "SAMEORIGIN"
    assert resp.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "camera=()" in resp.headers["permissions-policy"]
    assert resp.headers["strict-transport-security"].startswith("max-age=31536000")
    csp = resp.headers["content-security-policy"]
    for directive in (
        "default-src 'self'",
        "frame-ancestors 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "worker-src 'self' blob:",
        "connect-src 'self'",
        "wss://app.example.org",          # collab WebSocket, same host
        "upgrade-insecure-requests",
    ):
        assert directive in csp, directive


def test_csp_fonts_self_hosted_no_esm_sh():
    # Anti-slop lot 7: Excalidraw fonts are served from /fonts/ on the
    # same origin, so font-src stays 'self' and esm.sh is never allowed.
    csp = build_csp("https://app.example.org")
    assert "font-src 'self' data:" in csp
    assert "esm.sh" not in csp


def test_no_hsts_or_upgrade_over_plain_http():
    resp = _app().get("/")
    assert "strict-transport-security" not in resp.headers
    assert "upgrade-insecure-requests" not in resp.headers["content-security-policy"]


def test_csp_can_be_disabled_for_vite_dev_but_other_headers_stay():
    resp = _app(csp_enabled=False).get("/")
    assert "content-security-policy" not in resp.headers
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_existing_header_is_not_duplicated():
    resp = _app().get("/preset")
    assert resp.headers["x-frame-options"] == "DENY"


def test_csp_posthog_origin_only_when_configured():
    assert "posthog" not in build_csp("https://app.example.org")
    csp = build_csp("https://app.example.org", "https://eu.i.posthog.com")
    assert "https://eu.i.posthog.com" in csp
    # A malformed host must never inject extra directives.
    csp = build_csp(None, "https://x.example; script-src *")
    assert "script-src *" not in csp


def test_landing_nginx_sets_headers_including_asset_locations():
    conf = (REPO / "deploy/landing/default.conf").read_text()
    # server block + /assets/ + /brand/ (add_header is not inherited by
    # locations that define their own). The security.txt location repeats
    # HSTS (but intentionally no CSP for a plain-text disclosure file).
    assert conf.count("Content-Security-Policy") == 3
    assert conf.count("Strict-Transport-Security") == 4
    assert "location = /.well-known/security.txt" in conf
    assert "frame-ancestors 'self'" in conf


def test_demo_nginx_does_not_duplicate_app_headers():
    conf = (REPO / "deploy/demo/default.conf.template").read_text()
    assert not any(line.strip().startswith("add_header")
                   for line in conf.splitlines())
    assert "limit_req" in conf  # demo rate limiting stays at the proxy


# ── Rate limiting ─────────────────────────────────────────────────────────────

def _limited_app(**kwargs):
    app = FastAPI()

    @app.get("/api/auth/login")
    async def login():
        return {"ok": True}

    @app.get("/api/pad/list")
    async def pads():
        return {"ok": True}

    @app.get("/")
    async def root():
        return {"ok": True}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_text("hi")
        await websocket.close()

    app.add_middleware(RateLimitMiddleware, **kwargs)
    return TestClient(app)


def test_login_burst_eventually_429_with_retry_after():
    client = _limited_app(auth_per_minute=6)  # burst = 5
    codes = [client.get("/api/auth/login").status_code for _ in range(8)]
    assert codes[:5] == [200] * 5
    assert 429 in codes[5:]
    resp = client.get("/api/auth/login")
    assert resp.status_code == 429
    assert int(resp.headers["retry-after"]) >= 1
    # Other buckets are unaffected by the exhausted auth bucket.
    assert client.get("/api/pad/list").status_code == 200
    assert client.get("/").status_code == 200


def test_api_flood_429_but_general_pages_still_served():
    client = _limited_app(api_per_minute=100)  # burst = 20
    codes = [client.get("/api/pad/list").status_code for _ in range(25)]
    assert codes[:20] == [200] * 20
    assert 429 in codes[20:]
    assert client.get("/").status_code == 200


def test_auth_bucket_can_be_disabled_for_demo_auto_login():
    client = _limited_app(auth_per_minute=6, auth_enabled=False)
    codes = [client.get("/api/auth/login").status_code for _ in range(10)]
    assert codes == [200] * 10


def test_websocket_handshake_rate_limited():
    client = _limited_app(ws_per_minute=6)  # burst = 5
    for _ in range(5):
        with client.websocket_connect("/ws") as ws:
            assert ws.receive_text() == "hi"
    with pytest.raises(Exception):
        with client.websocket_connect("/ws"):
            pass


def test_token_bucket_refills_over_time():
    now = [0.0]
    bucket = TokenBucket(burst=2, per_minute=60, clock=lambda: now[0])
    assert bucket.allow("ip")[0]
    assert bucket.allow("ip")[0]
    ok, retry = bucket.allow("ip")
    assert not ok and retry == 1
    now[0] += 1.0  # one token per second at 60/min
    assert bucket.allow("ip")[0]
    assert bucket.allow("other-ip")[0]  # buckets are per key


@pytest.mark.parametrize("path,bucket", [
    ("/api/auth/login", "auth"), ("/api/auth/callback/", "auth"),
    ("/api/pad/list", "api"), ("/mcp", "api"), ("/mcp/tools", "api"),
    ("/", "general"), ("/assets/app.js", "general"),
])
def test_bucket_for_path(path, bucket):
    assert bucket_for_path(path) == bucket


def _scope(peer, headers=()):
    return {"client": (peer, 1234),
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers]}


def test_client_ip_ignores_spoofed_forwarded_headers_from_untrusted_peer():
    scope = _scope("203.0.113.9", [("X-Forwarded-For", "198.51.100.1"),
                                   ("CF-Connecting-IP", "198.51.100.2")])
    assert client_ip(scope, parse_trusted_proxies("172.23.0.5/32")) == "203.0.113.9"


def test_client_ip_uses_cf_header_behind_trusted_proxy():
    scope = _scope("172.23.0.5", [("X-Forwarded-For", "198.51.100.1, 172.23.0.5"),
                                  ("CF-Connecting-IP", "198.51.100.2")])
    assert client_ip(scope, parse_trusted_proxies("172.23.0.0/24")) == "198.51.100.2"


def test_client_ip_falls_back_to_first_forwarded_for_and_peer():
    trusted = parse_trusted_proxies("10.0.0.0/8")
    scope = _scope("10.0.0.2", [("X-Forwarded-For", "garbage, 198.51.100.7")])
    assert client_ip(scope, trusted) == "198.51.100.7"
    assert client_ip(_scope("10.0.0.2"), trusted) == "10.0.0.2"
    # Loopback peers (local reverse proxy) are trusted without configuration.
    scope = _scope("127.0.0.1", [("X-Forwarded-For", "198.51.100.8")])
    assert client_ip(scope) == "198.51.100.8"


# ── API docs gating on the real app (fresh interpreter, like boot) ───────────

def _boot_probe(tmp_path, env_extra):
    static_dir = tmp_path / "static"
    assets_dir = tmp_path / "assets"
    static_dir.mkdir(exist_ok=True)
    assets_dir.mkdir(exist_ok=True)
    (static_dir / "index.html").write_text("<html></html>")
    env = {**os.environ, "STATIC_DIR": str(static_dir),
           "ASSETS_DIR": str(assets_dir), "PYTHONPATH": str(BACKEND)}
    for name in ("PAD_DEV_MODE", "ALCOVE_DEMO_MODE", "ALCOVE_ENABLE_API_DOCS"):
        env.pop(name, None)
    env.update(env_extra)
    code = (
        "from fastapi.testclient import TestClient; import main; "
        "c = TestClient(main.app, base_url='http://localhost'); "
        "print({p: c.get(p).status_code for p in "
        "('/docs', '/redoc', '/openapi.json')}); "
        "r = c.get('/docs', headers={'X-Forwarded-Proto': 'https'}); "
        "print('hsts', 'strict-transport-security' in r.headers); "
        "print('csp', 'frame-ancestors' in r.headers.get('content-security-policy', ''))"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=env,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
    return result.stdout


def test_api_docs_hidden_in_production_by_default(tmp_path):
    out = _boot_probe(tmp_path, {})
    assert "'/docs': 404" in out and "'/redoc': 404" in out
    assert "'/openapi.json': 404" in out
    assert "hsts True" in out and "csp True" in out


def test_api_docs_hidden_in_public_demo(tmp_path):
    out = _boot_probe(tmp_path, {"PAD_DEV_MODE": "true",
                                 "ALCOVE_DEMO_MODE": "true"})
    assert "'/docs': 404" in out and "'/openapi.json': 404" in out


def test_api_docs_available_when_explicitly_enabled(tmp_path):
    out = _boot_probe(tmp_path, {"ALCOVE_ENABLE_API_DOCS": "true"})
    assert "'/docs': 200" in out and "'/openapi.json': 200" in out
