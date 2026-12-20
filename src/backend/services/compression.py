"""Origin compression (perf lot 2026-12-19).

The hosted instance sits behind Cloudflare, which gzips/brotlis at
the edge, but self-hosted instances (the Europe-compliant install
model) served everything raw: ~1.05 MB of shell JS/CSS and the full
pad-metadata JSON for a large library. Two halves:

- Static frontend files are precompressed at build time (``.br``
  and ``.gz`` siblings emitted by the Vite config) and served as
  variants by ``FrontendStaticFiles`` in main.py — zero per-request
  CPU. Brotli quality 11 at build time measured 2026-12-20 on the
  production shell: 224 675 B gzip -> 194 247 B brotli (-13.5 %),
  Monaco chunk 702 900 B -> 553 505 B (-21 %); the ``.br`` sibling
  is only emitted when it beats the ``.gz`` one, so preferring it
  can never serve a larger body.
- API JSON/text responses are gzipped here, on the fly, bounded:
  only ``/api/`` paths, only 200 responses with a compressible
  content type, never SSE/ndjson streams, never Range requests,
  never already-encoded bodies, and bodies above the cap stream
  through untouched instead of buffering without bound.
"""

from __future__ import annotations

import gzip

# Extensions the build precompresses and the static server may serve
# as a .br/.gz variant. Keep in sync with precompressAssets() in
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


def _accept_encoding_qvalues(
    headers: list[tuple[bytes, bytes]],
) -> dict[bytes, float]:
    """Parse Accept-Encoding into {token: qvalue} (RFC 9110 §12.5.3).

    A missing qvalue means q=1; ``q=0`` means "not acceptable" and
    must exclude the encoding (the previous token-only check served
    gzip to clients that explicitly refused it). Malformed qvalues
    are treated as q=0 for that token: never guess a client into an
    encoding it did not clearly accept. Repeated tokens keep the
    first occurrence, as do repeated headers (combined by proxies
    into one, in practice).
    """
    qvalues: dict[bytes, float] = {}
    for name, value in headers:
        if name.lower() != b"accept-encoding":
            continue
        for part in value.lower().split(b","):
            pieces = [piece.strip() for piece in part.split(b";")]
            token = pieces[0] if pieces else b""
            if not token or token in qvalues:
                continue
            qvalue = 1.0
            for param in pieces[1:]:
                if param.startswith(b"q="):
                    try:
                        qvalue = float(param[2:])
                    except ValueError:
                        qvalue = 0.0
                    qvalue = min(max(qvalue, 0.0), 1.0)
            qvalues[token] = qvalue
        break
    return qvalues


def accepts_encoding(headers: list[tuple[bytes, bytes]], encoding: bytes) -> bool:
    """True when Accept-Encoding allows ``encoding`` (explicitly or via
    a ``*`` wildcard with q>0; an explicit ``q=0`` wins over ``*``)."""
    qvalues = _accept_encoding_qvalues(headers)
    if encoding in qvalues:
        return qvalues[encoding] > 0
    return qvalues.get(b"*", 0.0) > 0


def accepts_gzip(headers: list[tuple[bytes, bytes]]) -> bool:
    return accepts_encoding(headers, b"gzip")


# Precompressed static variants in server-preference order. The build
# only emits a .br sibling when it is smaller than the .gz one, so
# brotli first is always the smallest body the client accepts.
STATIC_VARIANT_ENCODINGS = (b"br", b"gzip")


def preferred_static_encodings(
    headers: list[tuple[bytes, bytes]],
) -> list[bytes]:
    """Accepted static encodings, best first: higher qvalue wins,
    server preference (br before gzip) breaks ties. Empty when the
    client accepts neither (identity)."""
    qvalues = _accept_encoding_qvalues(headers)
    accepted = []
    for encoding in STATIC_VARIANT_ENCODINGS:
        qvalue = qvalues.get(encoding, qvalues.get(b"*", 0.0))
        if qvalue > 0:
            accepted.append((qvalue, encoding))
    # Stable sort: equal qvalues keep STATIC_VARIANT_ENCODINGS order.
    accepted.sort(key=lambda item: -item[0])
    return [encoding for _qvalue, encoding in accepted]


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
