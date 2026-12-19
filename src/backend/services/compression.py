"""Origin compression (perf lot 2026-12-19).

The hosted instance sits behind Cloudflare, which gzips/brotlis at
the edge, but self-hosted instances (the Europe-compliant install
model) served everything raw: ~1.05 MB of shell JS/CSS and the full
pad-metadata JSON for a large library. Two halves:

- Static frontend files are precompressed at build time (``.gz``
  siblings emitted by the Vite config) and served as variants by
  ``FrontendStaticFiles`` in main.py — zero per-request CPU.
- API JSON/text responses are gzipped here, on the fly, bounded:
  only ``/api/`` paths, only 200 responses with a compressible
  content type, never SSE/ndjson streams, never Range requests,
  never already-encoded bodies, and bodies above the cap stream
  through untouched instead of buffering without bound.
"""

from __future__ import annotations

import gzip

# Extensions the build precompresses and the static server may serve
# as a .gz variant. Keep in sync with precompressAssets() in
# src/frontend/vite.config.mts.
COMPRESSIBLE_EXTENSIONS = frozenset(
    {".js", ".mjs", ".css", ".html", ".svg", ".json", ".webmanifest", ".txt"}
)

_COMPRESSIBLE_CONTENT_TYPES = (
    "application/json",
    "text/plain",
    "text/csv",
    "text/html",
)

_MINIMUM_SIZE = 1024
# Above this, stream through raw: a response that large is an export
# or a pathological payload, not a boot-path JSON document.
_MAX_BUFFERED_SIZE = 16 * 1024 * 1024


def accepts_gzip(headers: list[tuple[bytes, bytes]]) -> bool:
    for name, value in headers:
        if name.lower() == b"accept-encoding":
            tokens = [t.strip().split(b";")[0] for t in value.lower().split(b",")]
            return b"gzip" in tokens or b"*" in tokens
    return False


def _header(headers: list[tuple[bytes, bytes]], name: bytes) -> bytes | None:
    for key, value in headers:
        if key.lower() == name:
            return value
    return None


class ApiGzipMiddleware:
    """Pure-ASGI gzip for /api/ JSON/text 200 responses."""

    def __init__(self, app, minimum_size: int = _MINIMUM_SIZE):
        self.app = app
        self.minimum_size = minimum_size

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return
        request_headers = scope.get("headers", [])
        if (
            scope.get("method") == "HEAD"
            or _header(request_headers, b"range") is not None
            or not accepts_gzip(request_headers)
        ):
            await self.app(scope, receive, send)
            return

        start_message = None
        queued_messages: list[dict] = []
        body_parts: list[bytes] = []
        body_size = 0
        passthrough = False

        async def send_wrapper(message):
            nonlocal start_message, body_size, passthrough
            if message["type"] == "http.response.start":
                headers = message.get("headers", [])
                content_type = (_header(headers, b"content-type") or b"").decode(
                    "latin-1"
                )
                compressible = (
                    message.get("status") == 200
                    and content_type.startswith(_COMPRESSIBLE_CONTENT_TYPES)
                    and _header(headers, b"content-encoding") is None
                )
                if not compressible:
                    passthrough = True
                    await send(message)
                else:
                    start_message = message
                return
            if message["type"] != "http.response.body":
                # Trailers and friends must not overtake a buffered
                # body; queue them until the body is flushed.
                if passthrough or start_message is None:
                    await send(message)
                else:
                    queued_messages.append(message)
                return
            if passthrough:
                await send(message)
                return
            body = message.get("body", b"")
            body_parts.append(body)
            body_size += len(body)
            if body_size > _MAX_BUFFERED_SIZE:
                # Too large to buffer: flush start + buffered chunks
                # raw and stream the rest untouched.
                passthrough = True
                await send(start_message)
                for part in body_parts:
                    await send(
                        {"type": "http.response.body", "body": part, "more_body": True}
                    )
                body_parts.clear()
                if not message.get("more_body", False):
                    await send({"type": "http.response.body", "body": b""})
                    for queued in queued_messages:
                        await send(queued)
                return
            if message.get("more_body", False):
                return
            # Complete body: compress if it is worth it.
            raw = b"".join(body_parts)
            if len(raw) < self.minimum_size:
                await send(start_message)
                await send({"type": "http.response.body", "body": raw})
                for queued in queued_messages:
                    await send(queued)
                return
            compressed = gzip.compress(raw, compresslevel=6, mtime=0)
            headers = [
                (k, v)
                for k, v in start_message.get("headers", [])
                if k.lower() not in (b"content-length", b"content-encoding")
            ]
            etag = _header(headers, b"etag")
            if etag is not None:
                headers = [(k, v) for k, v in headers if k.lower() != b"etag"]
                if etag.endswith(b'"'):
                    etag = etag[:-1] + b'-gz"'
                headers.append((b"etag", etag))
            vary = _header(headers, b"vary")
            if vary is None:
                headers.append((b"vary", b"Accept-Encoding"))
            elif b"accept-encoding" not in vary.lower():
                headers = [(k, v) for k, v in headers if k.lower() != b"vary"]
                headers.append((b"vary", vary + b", Accept-Encoding"))
            headers.append((b"content-encoding", b"gzip"))
            headers.append((b"content-length", str(len(compressed)).encode()))
            await send({**start_message, "headers": headers})
            await send({"type": "http.response.body", "body": compressed})
            for queued in queued_messages:
                await send(queued)

        await self.app(scope, receive, send_wrapper)
