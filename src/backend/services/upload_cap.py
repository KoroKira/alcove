"""Streaming upload caps for the ingest endpoints (issue #109).

FastAPI/Starlette spool the whole multipart body to a temp file before the
endpoint runs, so a size check inside the endpoint bounds memory but not
the disk an authenticated user can fill with one giant upload. This pure
ASGI middleware counts request-body bytes as they stream in for the ingest
upload routes and aborts with a clean 413 as soon as the cap is crossed —
before the body is fully spooled. A declared ``Content-Length`` above the
cap is rejected without reading a single byte.

Caps mirror the endpoint limits (same env vars) plus a small allowance for
multipart framing:

* ``/api/ingest/pdf`` and ``/api/ingest/file``: ``MAX_UPLOAD_BYTES``
  (default 25 MiB)
* ``/api/pad/restore`` and ``/api/pad/restore/preview``:
  ``RESTORE_MAX_BYTES`` (default 100 MiB, export archives carry attachments)
* ``/api/ingest/media/transcribe``: ``MEDIA_MAX_MB`` (default 20 GiB, the
  existing generous media cap — this only makes it enforceable early)

Every other route passes through untouched.
"""
from __future__ import annotations

import json
import os

_MULTIPART_OVERHEAD = 1024 * 1024


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def ingest_upload_caps() -> dict:
    """Path -> max request-body bytes, from the same env vars as the router."""
    upload = _int_env("MAX_UPLOAD_BYTES", 25 * 1024 * 1024)
    media = _int_env("MEDIA_MAX_MB", 20000) * 1024 * 1024
    restore = _int_env("RESTORE_MAX_BYTES", 100 * 1024 * 1024)
    return {
        "/api/ingest/pdf": upload + _MULTIPART_OVERHEAD,
        "/api/ingest/file": upload + _MULTIPART_OVERHEAD,
        "/api/pad/restore": restore + _MULTIPART_OVERHEAD,
        "/api/pad/restore/preview": restore + _MULTIPART_OVERHEAD,
        "/api/ingest/media/transcribe": media + _MULTIPART_OVERHEAD,
    }


class _UploadTooLarge(Exception):
    pass


class IngestUploadCapMiddleware:
    """ASGI middleware: 413 past the per-route upload cap, mid-stream."""

    def __init__(self, app, caps=None):
        self.app = app
        self.caps = caps if caps is not None else ingest_upload_caps()

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") != "POST":
            await self.app(scope, receive, send)
            return
        cap = self.caps.get(scope.get("path", ""))
        if cap is None:
            await self.app(scope, receive, send)
            return

        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = None
                if declared is not None and declared > cap:
                    await self._send_413(send)
                    return
                break

        total = 0

        async def counting_receive():
            nonlocal total
            message = await receive()
            if message.get("type") == "http.request":
                total += len(message.get("body", b""))
                if total > cap:
                    raise _UploadTooLarge()
            return message

        try:
            await self.app(scope, counting_receive, send)
        except _UploadTooLarge:
            # The endpoint never ran (multipart parsing was still spooling),
            # so no response has started: answer 413 ourselves.
            await self._send_413(send)

    @staticmethod
    async def _send_413(send):
        body = json.dumps({"detail": "Fichier trop volumineux"}).encode()
        await send({
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        })
        await send({"type": "http.response.body", "body": body})
