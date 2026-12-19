"""Structured access log (OOM incident 2026-12-19).

One JSON line per HTTP request: method, route template, status and
duration. Deliberately no query string, headers, cookies, user id or
body -- the point is to see *which route* was in flight when memory
spiked, without logging anything a user wrote. The route template
(e.g. /api/pad/{pad_id}) is used instead of the raw path so pad
ids and share tokens in URLs never land in logs; unmatched requests
log route: null.
"""

import json
import logging
import time

logger = logging.getLogger("alcove.access")


class AccessLogMiddleware:
    """Pure-ASGI middleware; does not buffer request/response bodies."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        status = None

        async def send_with_status(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_with_status)
        finally:
            route = scope.get("route")
            logger.info(
                "%s",
                json.dumps(
                    {
                        "event": "http_access",
                        "method": scope.get("method"),
                        "route": getattr(route, "path", None),
                        "status": status,
                        "duration_ms": round(
                            (time.perf_counter() - started) * 1000, 1
                        ),
                    },
                    separators=(",", ":"),
                ),
            )
