"""Streaming request-body caps (issues #109, lot A robustesse).

FastAPI/Starlette read the whole request body (multipart spools to a
temp file, JSON buffers in RAM) before the endpoint runs, so a size
check inside the endpoint bounds neither the disk nor the memory an
authenticated user can fill with one giant request. This pure ASGI
middleware counts request-body bytes as they stream in and aborts
with a clean 413 as soon as the cap is crossed -- before the body is
fully spooled/buffered. A declared ``Content-Length`` above the cap
is rejected without reading a single byte.

Two tiers:

* Default cap for every state-changing route (POST/PUT/PATCH/DELETE):
  ``ALCOVE_MAX_REQUEST_BYTES`` (default 4 MiB). Pad writes are capped
  tighter downstream (MAX_DATA_BYTES = 2 MB), chat/quiz/ollama
  payloads are far below this; 4 MiB leaves headroom for structured
  pad saves and conversation persistence while bounding RAM. Set the
  env var to 0 to disable the default tier (upload exceptions below
  stay capped).
* Upload exceptions, mirroring the endpoint limits (same env vars)
  plus a small allowance for multipart framing:

  - ``/api/ingest/pdf`` and ``/api/ingest/file``: ``MAX_UPLOAD_BYTES``
    (default 25 MiB)
  - ``/api/pad/restore`` and ``/api/pad/restore/preview``:
    ``RESTORE_MAX_BYTES`` (default 100 MiB, export archives carry
    attachments)
  - ``/api/ingest/media/transcribe``: ``MEDIA_MAX_MB`` (default
    20 GiB, the existing generous media cap -- this only makes it
    enforceable early)
"""
from __future__ import annotations

import json
import os

_MULTIPART_OVERHEAD = 1024 * 1024
_BODY_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
DEFAULT_MAX_REQUEST_BYTES = 4 * 1024 * 1024
# Safe media default, shared with routers/ingest_router.py (lot E).
DEFAULT_MEDIA_MAX_MB = 2048


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def default_request_cap() -> int:
    """Global body cap in bytes; <= 0 disables the default tier."""
    return _int_env("ALCOVE_MAX_REQUEST_BYTES", DEFAULT_MAX_REQUEST_BYTES)


def ingest_upload_caps() -> dict:
    """Path -> max request-body bytes, from the same env vars as the router."""
    upload = _int_env("MAX_UPLOAD_BYTES", 25 * 1024 * 1024)
    media = _int_env("MEDIA_MAX_MB", DEFAULT_MEDIA_MAX_MB) * 1024 * 1024
    restore = _int_env("RESTORE_MAX_BYTES", 100 * 1024 * 1024)
    return {
        "/api/ingest/pdf": upload + _MULTIPART_OVERHEAD,
        "/api/ingest/file": upload + _MULTIPART_OVERHEAD,
        "/api/pad/restore": restore + _MULTIPART_OVERHEAD,
        "/api/pad/restore/preview": restore + _MULTIPART_OVERHEAD,
        "/api/ingest/media/transcribe": media + _MULTIPART_OVERHEAD,
    }


def ingest_upload_concurrency() -> dict:
    """Path -> max simultaneous uploads (spool bound, see module doc)."""
    media = max(1, _int_env("INGEST_MEDIA_UPLOAD_CONCURRENCY", 2))
    docs = max(1, _int_env("INGEST_DOC_UPLOAD_CONCURRENCY", 4))
    restore = max(1, _int_env("INGEST_RESTORE_UPLOAD_CONCURRENCY", 2))
    return {
        "/api/ingest/pdf": docs,
        "/api/ingest/file": docs,
        "/api/pad/restore": restore,
        "/api/pad/restore/preview": restore,
        "/api/ingest/media/transcribe": media,
    }


class _BodyTooLarge(Exception):
    pass


_UploadTooLarge = _BodyTooLarge


class RequestBodyCapMiddleware:
    """ASGI middleware: 413 past the per-route cap, mid-stream.

    ``caps`` maps exact paths to their (upload) cap; every other
    state-changing route falls under ``default_cap`` (env
    ALCOVE_MAX_REQUEST_BYTES, 4 MiB, when not given; <= 0 disables).
    """

    def __init__(self, app, caps=None, default_cap=None, concurrency=None):
        self.app = app
        self.caps = caps if caps is not None else ingest_upload_caps()
        self.default_cap = (
            default_request_cap() if default_cap is None else default_cap
        )
        self.concurrency = (
            concurrency if concurrency is not None
            else ingest_upload_concurrency()
        )
        self._active: dict = {}

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") not in _BODY_METHODS:
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path in self.caps:
            cap = self.caps[path]
            detail = "Fichier trop volumineux"
        elif self.default_cap and self.default_cap > 0:
            cap = self.default_cap
            detail = "Corps de requête trop volumineux"
        else:
            await self.app(scope, receive, send)
            return

        # Concurrency slot first (upload routes only): refusing here
        # costs no spool. Check-and-increment is synchronous (no
        # await between), atomic on the event loop without a lock.
        limit = self.concurrency.get(path) if path in self.caps else None
        if limit is not None:
            if self._active.get(path, 0) >= limit:
                await self._send_json(
                    send, 429,
                    "Trop d'uploads simultanés, réessaie dans un instant",
                )
                return
            self._active[path] = self._active.get(path, 0) + 1
        try:
            await self._call_capped(scope, receive, send, cap, detail)
        finally:
            if limit is not None:
                self._active[path] -= 1

    async def _call_capped(self, scope, receive, send, cap, detail):
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = None
                if declared is not None and declared > cap:
                    await self._send_413(send, detail)
                    return
                break

        total = 0
        response_started = False

        async def counting_receive():
            nonlocal total
            message = await receive()
            if message.get("type") == "http.request":
                total += len(message.get("body", b""))
                if total > cap:
                    raise _BodyTooLarge()
            return message

        async def tracking_send(message):
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except _BodyTooLarge:
            if response_started:
                # Too late for a clean 413: abort the connection
                # rather than let the oversized body keep streaming.
                raise
            # The endpoint never ran (body still spooling/buffering),
            # so no response has started: answer 413 ourselves.
            await self._send_413(send, detail)

    @staticmethod
    async def _send_413(send, detail):
        await RequestBodyCapMiddleware._send_json(send, 413, detail)

    @staticmethod
    async def _send_json(send, status, detail):
        body = json.dumps({"detail": detail}).encode()
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        })
        await send({"type": "http.response.body", "body": body})


# Historical name (issue #109 upload-only era); same middleware.
IngestUploadCapMiddleware = RequestBodyCapMiddleware
