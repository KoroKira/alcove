"""Per-client-IP token-bucket rate limiting (issue #105).

The public demo already rate-limits at its nginx proxy (deploy/demo);
the real app had nothing: 80 rapid requests to the app/login produced
zero 429s in the 2026-12-15 audit. This middleware adds generous,
NAT-aware limits inside the app so every deployment shape (tunnel,
self-host, friends) is covered without extra infrastructure:

- auth (``/api/auth/login`` + ``/callback``): burst 30, then 60/min.
  A classroom behind one NAT IP can still log in; credential-stuffing
  loops and login spam cannot run unbounded.
- api (``/api/*``, ``/mcp*``): burst 180, then 900/min (15/s sustained,
  in line with the demo proxy's 12 r/s API zone).
- general (everything else, static assets included): burst 300, then
  1500/min, so a first SPA load from a shared NAT IP is never throttled
  but a sustained flood is.
- websocket handshakes: burst 30, then 60/min (reconnect storms).

Buckets are per-process memory: with API_WORKERS>1 the effective limit is
multiplied by the worker count (documented, acceptable for abuse
dampening; Redis-backed admission already exists for AI inference).

Client IP: the socket peer by default. ``CF-Connecting-IP`` /
``X-Forwarded-For`` are only honoured when the peer is inside
ALCOVE_TRUSTED_PROXY_IPS (comma-separated IPs/CIDRs) or is loopback —
otherwise any direct client could spoof its bucket key to evade limits
or frame another IP. Behind the Cloudflare tunnel the operator must set
ALCOVE_TRUSTED_PROXY_IPS to the tunnel/proxy container address, exactly
like the demo nginx ``set_real_ip_from``; without it every visitor shares
the tunnel's bucket and the auth limit becomes global.
"""
from __future__ import annotations

import ipaddress
import json
import math
import time
from typing import Callable, Iterable, Optional

AUTH_PATHS = frozenset({"/api/auth/login", "/api/auth/callback"})


class TokenBucket:
    """Classic token bucket; ``allow`` returns (ok, retry_after_seconds)."""

    def __init__(self, burst: float, per_minute: float,
                 clock: Callable[[], float] = time.monotonic):
        self.capacity = float(burst)
        self.refill_per_second = float(per_minute) / 60.0
        self.clock = clock
        self._state: dict[str, tuple[float, float]] = {}

    def allow(self, key: str) -> tuple[bool, int]:
        now = self.clock()
        tokens, updated = self._state.get(key, (self.capacity, now))
        tokens = min(self.capacity,
                     tokens + (now - updated) * self.refill_per_second)
        if tokens >= 1.0:
            self._state[key] = (tokens - 1.0, now)
            return True, 0
        self._state[key] = (tokens, now)
        retry = math.ceil((1.0 - tokens) / self.refill_per_second)
        return False, max(1, retry)

    def prune(self, max_entries: int = 10_000) -> None:
        """Drop refilled buckets so the dict cannot grow without bound."""
        if len(self._state) <= max_entries:
            return
        now = self.clock()
        self._state = {
            key: (tokens, updated)
            for key, (tokens, updated) in self._state.items()
            if tokens + (now - updated) * self.refill_per_second < self.capacity
        }


def parse_trusted_proxies(raw: str) -> tuple:
    networks = []
    for item in (raw or "").split(","):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            continue  # a typo must not crash boot; it just trusts nothing extra
    return tuple(networks)


def _valid_ip(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    value = value.strip()
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def client_ip(scope, trusted_proxies: Iterable = ()) -> str:
    peer = (scope.get("client") or ("unknown", 0))[0] or "unknown"
    peer_ip = _valid_ip(peer)
    if peer_ip is None:
        return peer
    addr = ipaddress.ip_address(peer_ip)
    trusted = addr.is_loopback or any(addr in net for net in trusted_proxies)
    if not trusted:
        return peer_ip
    headers = {k.decode("latin-1").lower(): v.decode("latin-1")
               for k, v in scope.get("headers", [])}
    cf_ip = _valid_ip(headers.get("cf-connecting-ip"))
    if cf_ip:
        return cf_ip
    forwarded = headers.get("x-forwarded-for", "")
    for candidate in forwarded.split(","):
        ip = _valid_ip(candidate)
        if ip:
            return ip
    return peer_ip


def bucket_for_path(path: str) -> str:
    normalized = path.rstrip("/") or "/"
    if normalized in AUTH_PATHS:
        return "auth"
    if normalized.startswith("/api/") or normalized == "/mcp" \
            or normalized.startswith("/mcp/"):
        return "api"
    return "general"


class RateLimitMiddleware:
    """Pure ASGI middleware answering 429 + Retry-After when a bucket empties."""

    def __init__(
        self,
        app,
        *,
        auth_per_minute: float = 60,
        api_per_minute: float = 900,
        general_per_minute: float = 1500,
        ws_per_minute: float = 60,
        trusted_proxies: Iterable = (),
        auth_enabled: bool = True,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.app = app
        self.trusted_proxies = tuple(trusted_proxies)
        self.auth_enabled = auth_enabled
        self.buckets = {
            # Burst = half a minute of budget for auth/ws, a fifth for
            # api/general: absorbs page-load spikes, caps sustained abuse.
            "auth": TokenBucket(max(5, auth_per_minute / 2), auth_per_minute, clock),
            "api": TokenBucket(max(20, api_per_minute / 5), api_per_minute, clock),
            "general": TokenBucket(max(30, general_per_minute / 5),
                                   general_per_minute, clock),
            "ws": TokenBucket(max(5, ws_per_minute / 2), ws_per_minute, clock),
        }

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        ip = client_ip(scope, self.trusted_proxies)
        if scope["type"] == "websocket":
            ok, retry = self.buckets["ws"].allow(ip)
            if not ok:
                await send({"type": "websocket.close", "code": 1013})
                return
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "/")
        names = ["general"]
        specific = bucket_for_path(path)
        if specific != "general" and (specific != "auth" or self.auth_enabled):
            names.append(specific)
        for name in names:
            bucket = self.buckets[name]
            ok, retry = bucket.allow(ip)
            bucket.prune()
            if not ok:
                body = json.dumps({"detail": "Too many requests"}).encode()
                await send({
                    "type": "http.response.start",
                    "status": 429,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                        (b"retry-after", str(retry).encode()),
                    ],
                })
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)
