"""Security response headers for the Alcove HTTP surface (issue #105).

Pure ASGI middleware (same pattern as ``services.host_guard``) so it also
covers responses produced by inner middleware (CSRF/demo 403s, rate-limit
429s) and static files, without BaseHTTPMiddleware's streaming pitfalls.

CSP choices, driven by what the SPA actually loads today:

- ``script-src 'unsafe-inline'``: vite-plugin-pwa is configured with
  ``injectRegister: 'inline'``, so index.html carries an inline
  service-worker registration script whose hash changes per build.
- ``'wasm-unsafe-eval'`` + jsdelivr/tessdata allowances: the document pad's
  OCR (tesseract.js, lazily imported) loads its worker, WASM core and
  language data from those CDNs by default and fails silently if blocked.
  Self-hosting the tesseract assets would let us drop these three origins.
- ``style-src 'unsafe-inline'``: React inline styles plus Monaco/Excalidraw
  injected stylesheets.
- ``font-src 'self' data:``: Excalidraw fonts are self-hosted under
  ``/fonts/`` (EXCALIDRAW_ASSET_PATH + the vite copy plugin), so the
  library's esm.sh fallback is never fetched and needs no allowance.
- ``img-src/media-src https:``: Gravatar avatars and user-embedded external
  images/videos in pads; ``data:``/``blob:`` for pasted images and PDF
  previews.
- ``frame-src https: blob:``: YouTube-nocookie embeds, the optional ttyd
  terminal iframe (operator-configured origin), blob PDF previews and the
  sandboxed srcDoc HTML preview.
- ``connect-src``: same-origin API + the WebSocket origin derived from
  FRONTEND_URL (ws/wss), plus the configured PostHog host when set.
  PostHog session-recording/toolbar assets (``*-assets.i.posthog.com``)
  are deliberately not allowed; enabling those features needs a CSP update.
- ``worker-src 'self' blob:``: service worker, Monaco/Excalidraw workers.

HSTS and ``upgrade-insecure-requests`` are only sent when the request is
HTTPS (directly or via X-Forwarded-Proto from the tunnel/proxy). Spoofing
X-Forwarded-Proto can only add these headers to the spoofer's own response,
and browsers ignore HSTS received over plain HTTP, so this is safe without
a trusted-proxy check (unlike client-IP resolution in rate_limit.py).

In Vite dev mode (no static build) the CSP is skipped entirely: HMR needs
inline scripts and a cross-origin WebSocket to the dev server. Every other
header still applies.
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urlsplit

HSTS_VALUE = "max-age=31536000; includeSubDomains"
PERMISSIONS_POLICY = (
    "camera=(), microphone=(), geolocation=(), payment=(), usb=(), "
    "display-capture=(), clipboard-write=(self), "
    'fullscreen=(self "https://www.youtube-nocookie.com")'
)


def _origin(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    parts = urlsplit(url.strip())
    # Strict host[:port] only: a malformed env value must never be able to
    # smuggle extra CSP directives into the header.
    if parts.scheme in ("http", "https") and re.fullmatch(
            r"[A-Za-z0-9.-]+(:[0-9]{1,5})?", parts.netloc):
        return f"{parts.scheme}://{parts.netloc}"
    return None


def _websocket_origin(url: Optional[str]) -> Optional[str]:
    origin = _origin(url)
    if not origin:
        return None
    scheme, _, netloc = origin.partition("://")
    return f"{'wss' if scheme == 'https' else 'ws'}://{netloc}"


def build_csp(
    frontend_url: Optional[str] = None,
    posthog_host: Optional[str] = None,
    upgrade_insecure: bool = False,
) -> str:
    connect = ["'self'", "https://cdn.jsdelivr.net",
               "https://tessdata.projectnaptha.com"]
    ws_origin = _websocket_origin(frontend_url)
    if ws_origin:
        connect.append(ws_origin)
    posthog_origin = _origin(posthog_host)
    if posthog_origin and posthog_origin not in connect:
        connect.append(posthog_origin)

    directives = [
        "default-src 'self'",
        "script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' "
        "https://cdn.jsdelivr.net",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob: https:",
        "font-src 'self' data:",
        "connect-src " + " ".join(connect),
        "media-src 'self' data: blob: https:",
        "worker-src 'self' blob: https://cdn.jsdelivr.net",
        "child-src 'self' blob:",
        "frame-src 'self' blob: https:",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "manifest-src 'self'",
        "frame-ancestors 'self'",
    ]
    if upgrade_insecure:
        directives.append("upgrade-insecure-requests")
    return "; ".join(directives)


def _is_https(scope) -> bool:
    if scope.get("scheme") == "https":
        return True
    for name, value in scope.get("headers", []):
        if name == b"x-forwarded-proto":
            return value.decode("latin-1").split(",")[0].strip().lower() == "https"
    return False


class SecurityHeadersMiddleware:
    """Add security headers to every HTTP response (never duplicates)."""

    def __init__(
        self,
        app,
        *,
        csp_enabled: bool = True,
        frontend_url: Optional[str] = None,
        posthog_host: Optional[str] = None,
    ):
        self.app = app
        self.csp_enabled = csp_enabled
        self.frontend_url = frontend_url
        self.posthog_host = posthog_host

    def _headers(self, https: bool) -> list[tuple[bytes, bytes]]:
        headers = [
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"SAMEORIGIN"),
            (b"referrer-policy", b"strict-origin-when-cross-origin"),
            (b"permissions-policy", PERMISSIONS_POLICY.encode()),
        ]
        if self.csp_enabled:
            csp = build_csp(self.frontend_url, self.posthog_host,
                            upgrade_insecure=https)
            headers.append((b"content-security-policy", csp.encode()))
        if https:
            headers.append((b"strict-transport-security", HSTS_VALUE.encode()))
        return headers

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        extra = self._headers(_is_https(scope))

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                present = {name.lower() for name, _ in message.get("headers", [])}
                message = {
                    **message,
                    "headers": [
                        *message.get("headers", []),
                        *[(n, v) for n, v in extra if n not in present],
                    ],
                }
            await send(message)

        await self.app(scope, receive, send_with_headers)
