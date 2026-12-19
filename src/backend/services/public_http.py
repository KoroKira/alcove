"""HTTP helpers for user-supplied public URLs (SSRF-hardened, issue #109).

Threat model: an authenticated user supplies an arbitrary URL and the server
fetches it (web/PDF/YouTube-caption ingest, clipper). The fetch must never
reach loopback, Docker, cloud metadata, or the private LAN — including via
DNS rebinding or redirects — and must not let a hostile origin exhaust
memory with an unbounded response body.

How each hole is closed:

* **No TOCTOU / DNS rebinding.** The hostname is resolved exactly once per
  hop, every returned address is checked to be globally routable, and the
  TCP connection is then opened *to one of those validated IPs* — the name
  is never resolved a second time by an HTTP client. TLS still uses the
  original hostname for SNI and certificate verification, and the ``Host``
  header carries the original authority, so virtual hosting works.
* **Ports.** Only 80/443 by default (``PUBLIC_HTTP_EXTRA_PORTS`` lets the
  operator widen this, e.g. ``8080,8443``); anything else is rejected
  before any DNS lookup, on the initial URL and on every redirect hop.
* **Redirects.** Followed manually, at most ``max_redirects`` hops, each hop
  re-validated and re-resolved from scratch. ``Authorization``/``Cookie``
  headers are dropped when the host changes or the scheme downgrades.
* **Response size.** The body is streamed with a hard cap
  (``max_bytes``, default ``PUBLIC_HTTP_MAX_BYTES`` = 16 MiB). A declared
  ``Content-Length`` above the cap aborts before the body is read; chunked
  or close-delimited bodies abort as soon as the cap is crossed. The cap
  applies to the *decompressed* bytes too, so a gzip bomb cannot expand
  past it in memory.
* **Time.** One total deadline covers DNS, connect, TLS, redirects and the
  body (``timeout`` seconds); each connect attempt is additionally capped
  at 5 s. A slow-drip origin therefore holds the request for at most
  ``timeout`` seconds.

Residual risks (documented, accepted): HTTP/1.1 only (no h2 — some origins
serve slightly different content, never a security issue); a public IP that
the operator's own infrastructure also answers on (split-horizon / hairpin
NAT) is indistinguishable from a public host and remains reachable on
80/443; DNS answers are trusted for the *set* of public IPs (a compromised
resolver can point a name at any public IP, but TLS certificate checks
still bind HTTPS to the hostname).
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import socket
import ssl
import zlib
from typing import Awaitable, Callable, Optional
from urllib.parse import quote, urlencode, urljoin, urlsplit

import httpx
from fastapi import HTTPException

logger = logging.getLogger(__name__)

_DEFAULT_MAX_BYTES = 16 * 1024 * 1024
_MAX_HEADER_BYTES = 64 * 1024
_CONNECT_TIMEOUT = 5.0
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
# Headers we always set ourselves or that must not be forwarded verbatim.
_DROP_REQUEST_HEADERS = {
    "host", "content-length", "connection", "accept-encoding",
    "transfer-encoding", "keep-alive", "proxy-connection",
}
_SENSITIVE_HEADERS = {"authorization", "cookie"}
_DROP_RESPONSE_HEADERS = {
    "content-encoding", "content-length", "transfer-encoding",
    "connection", "keep-alive",
}

# Test seams: resolver(host, port) -> [ip, ...];
# opener(ip, port, use_tls, server_hostname, connect_timeout) -> (reader, writer)
# where reader.read(n) -> bytes and writer has write/drain/close.
Resolver = Callable[[str, int], Awaitable[list]]
Opener = Callable[[str, int, bool, str, float], Awaitable[tuple]]

_ssl_context: Optional[ssl.SSLContext] = None


def _default_max_bytes() -> int:
    try:
        return max(1, int(os.getenv("PUBLIC_HTTP_MAX_BYTES", str(_DEFAULT_MAX_BYTES))))
    except ValueError:
        return _DEFAULT_MAX_BYTES


def _allowed_ports() -> set:
    ports = {80, 443}
    for raw in os.getenv("PUBLIC_HTTP_EXTRA_PORTS", "").split(","):
        raw = raw.strip()
        if raw.isdigit():
            ports.add(int(raw))
    return ports


def _is_public_ip(ip: ipaddress._BaseAddress) -> bool:
    """True only for globally routable unicast addresses.

    Unwraps IPv4-mapped / 6to4 / Teredo IPv6 forms so an embedded private
    IPv4 cannot smuggle itself past the check.
    """
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = ip.ipv4_mapped or ip.sixtofour
        if embedded is not None:
            return _is_public_ip(embedded)
        if ip.teredo is not None:
            return _is_public_ip(ip.teredo[1])
    return bool(
        ip.is_global
        and not ip.is_multicast
        and not ip.is_unspecified
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_private
        and not ip.is_reserved
    )


class _Target:
    """A parsed, port-checked URL plus its validated addresses."""

    def __init__(self, url: str):
        self.url = url
        parsed = urlsplit(url)
        self.scheme = parsed.scheme.lower()
        if self.scheme not in {"http", "https"} or not parsed.hostname:
            raise HTTPException(400, "URL publique http/https attendue")
        if parsed.username or parsed.password:
            raise HTTPException(400, "Les identifiants intégrés à l'URL sont interdits")
        try:
            explicit_port = parsed.port
        except ValueError as exc:
            raise HTTPException(400, "Port invalide dans l'URL") from exc
        self.port = explicit_port or (443 if self.scheme == "https" else 80)
        if self.port not in _allowed_ports():
            raise HTTPException(
                400, "Port sortant interdit (80/443 uniquement par défaut)"
            )
        host = parsed.hostname.rstrip(".")
        if "%" in host:  # IPv6 zone ids (fe80::1%eth0) are never public
            raise HTTPException(400, "URL publique http/https attendue")
        self.host = host
        try:
            self.ip_literal: Optional[str] = str(ipaddress.ip_address(host))
        except ValueError:
            self.ip_literal = None
        if self.ip_literal is not None:
            self.ascii_host = self.ip_literal
        else:
            try:
                self.ascii_host = host.encode("idna").decode("ascii")
            except (UnicodeError, ValueError) as exc:
                raise HTTPException(400, "Nom d'hôte invalide") from exc
        self.path = parsed.path or "/"
        self.query = parsed.query
        self.addresses: list = []

    @property
    def use_tls(self) -> bool:
        return self.scheme == "https"

    @property
    def host_header(self) -> str:
        host = f"[{self.ascii_host}]" if ":" in self.ascii_host else self.ascii_host
        default = 443 if self.use_tls else 80
        return host if self.port == default else f"{host}:{self.port}"


async def _resolve_default(host: str, port: int) -> list:
    loop = asyncio.get_running_loop()
    infos = await loop.run_in_executor(
        None,
        lambda: socket.getaddrinfo(
            host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
        ),
    )
    seen: list = []
    for info in infos:
        ip = info[4][0]
        if ip not in seen:
            seen.append(ip)
    return seen


async def _validate_and_resolve(
    target: _Target, resolver: Optional[Resolver]
) -> list:
    """Resolve once and require *every* answer to be a public address.

    Rejecting the whole name when any answer is private (rather than
    filtering) also defeats round-robin rebinding tricks.
    """
    if target.ip_literal is not None:
        addresses = [target.ip_literal]
    else:
        resolve = resolver or _resolve_default
        try:
            addresses = await resolve(target.ascii_host, target.port)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(400, "Nom d'hôte introuvable") from exc
    if not addresses:
        raise HTTPException(400, "Nom d'hôte introuvable")
    for raw in addresses:
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError as exc:
            raise HTTPException(502, "Réponse DNS invalide") from exc
        if not _is_public_ip(ip):
            raise HTTPException(
                400, "Les adresses réseau privées ou locales sont interdites"
            )
    target.addresses = list(addresses)
    return target.addresses


async def validate_public_url(
    url: str, *, _resolver: Optional[Resolver] = None
) -> list:
    """Validate scheme/port/credentials and that the host resolves only to
    public addresses. Returns the validated IP list."""
    target = _Target(url)
    return await _validate_and_resolve(target, _resolver)


async def _open_default(
    ip: str, port: int, use_tls: bool, server_hostname: str, timeout: float
) -> tuple:
    global _ssl_context
    if use_tls:
        if _ssl_context is None:
            _ssl_context = ssl.create_default_context()
        return await asyncio.wait_for(
            asyncio.open_connection(
                ip, port, ssl=_ssl_context, server_hostname=server_hostname
            ),
            timeout,
        )
    return await asyncio.wait_for(asyncio.open_connection(ip, port), timeout)


class _BufferedReader:
    """Minimal buffering over reader.read(n) (fakeable in tests)."""

    def __init__(self, reader, deadline: float):
        self._reader = reader
        self._buf = bytearray()
        self._eof = False
        self._deadline = deadline

    async def _fill(self) -> bool:
        if self._eof:
            return False
        remaining = self._deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise HTTPException(502, "Délai dépassé en récupérant l'URL")
        try:
            chunk = await asyncio.wait_for(self._reader.read(65536), remaining)
        except (asyncio.TimeoutError, TimeoutError) as exc:
            raise HTTPException(502, "Délai dépassé en récupérant l'URL") from exc
        if not chunk:
            self._eof = True
            return False
        self._buf += chunk
        return True

    async def readline(self, limit: int) -> bytes:
        while True:
            idx = self._buf.find(b"\n")
            if idx >= 0:
                line = bytes(self._buf[: idx + 1])
                del self._buf[: idx + 1]
                return line
            if len(self._buf) > limit:
                raise HTTPException(502, "Réponse HTTP invalide (en-têtes trop gros)")
            if not await self._fill():
                line = bytes(self._buf)
                self._buf.clear()
                return line

    async def read_some(self, n: int) -> bytes:
        """Up to n bytes; b"" only at EOF."""
        while not self._buf:
            if not await self._fill():
                return b""
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    async def read_exactly(self, n: int) -> bytes:
        parts = []
        remaining = n
        while remaining > 0:
            chunk = await self.read_some(remaining)
            if not chunk:
                raise HTTPException(502, "Réponse HTTP tronquée")
            parts.append(chunk)
            remaining -= len(chunk)
        return b"".join(parts)


class _BodySink:
    """Streaming decompression + hard cap on raw and decompressed bytes.

    Without ``writer`` the body accumulates in memory (the historic
    behaviour, bounded by ``max_bytes``). With a binary ``writer`` each
    decompressed chunk goes straight to it (a temp file for large audio
    downloads) and nothing is retained: ``out_len`` still tracks the
    decompressed total so the same cap applies either way.
    """

    def __init__(self, content_encoding: str, max_bytes: int, writer=None):
        self.max_bytes = max_bytes
        self.raw_total = 0
        self.writer = writer
        self.out = bytearray()
        self.out_len = 0
        encoding = content_encoding.strip().lower()
        self._decompressor = None
        self._deflate_fallback = False
        if encoding in {"", "identity"}:
            pass
        elif encoding in {"gzip", "x-gzip"}:
            self._decompressor = zlib.decompressobj(31)
        elif encoding == "deflate":
            self._decompressor = zlib.decompressobj(15)
            self._deflate_fallback = True
        else:
            raise HTTPException(
                502, f"Encodage de réponse non géré : {encoding[:32]}"
            )

    def _emit(self, data: bytes) -> None:
        if not data:
            return
        if self.out_len + len(data) > self.max_bytes:
            raise HTTPException(413, "Réponse distante trop volumineuse")
        self.out_len += len(data)
        if self.writer is not None:
            self.writer.write(data)
        else:
            self.out += data

    def feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        self.raw_total += len(chunk)
        if self.raw_total > self.max_bytes:
            raise HTTPException(413, "Réponse distante trop volumineuse")
        if self._decompressor is None:
            data = chunk
        else:
            try:
                # Bound the expansion of this chunk so a bomb cannot
                # allocate far past the cap before we check it.
                budget = self.max_bytes - self.out_len + 1
                data = self._decompressor.decompress(chunk, budget)
            except zlib.error:
                if not self._deflate_fallback or self.out_len:
                    raise HTTPException(502, "Réponse HTTP illisible (décompression)")
                # Some servers send raw DEFLATE despite the spec.
                self._decompressor = zlib.decompressobj(-15)
                self._deflate_fallback = False
                budget = self.max_bytes - self.out_len + 1
                try:
                    data = self._decompressor.decompress(chunk, budget)
                except zlib.error as exc:
                    raise HTTPException(
                        502, "Réponse HTTP illisible (décompression)"
                    ) from exc
        self._emit(data)

    def finish(self) -> bytes:
        if self._decompressor is not None:
            try:
                budget = self.max_bytes - self.out_len + 1
                tail = self._decompressor.flush(budget)
            except zlib.error as exc:
                raise HTTPException(
                    502, "Réponse HTTP illisible (décompression)"
                ) from exc
            self._emit(tail)
        # With a writer the bytes are already on disk; nothing to return.
        return b"" if self.writer is not None else bytes(self.out)


async def _read_body(
    reader: _BufferedReader,
    headers: dict,
    status: int,
    max_bytes: int,
    encoding: str,
    writer=None,
) -> tuple:
    """Read the body under the cap. Returns (body, decompressed_total);
    body is b"" when streaming to ``writer``."""
    if status in {204, 304} or 100 <= status < 200:
        return b"", 0
    sink = _BodySink(encoding, max_bytes, writer=writer)
    transfer = headers.get("transfer-encoding", "").lower()
    if "chunked" in transfer:
        while True:
            line = await reader.readline(8192)
            if not line:
                raise HTTPException(502, "Réponse HTTP tronquée")
            size_text = line.split(b";", 1)[0].strip()
            try:
                size = int(size_text, 16)
            except ValueError as exc:
                raise HTTPException(502, "Réponse HTTP invalide (chunked)") from exc
            if size == 0:
                # Trailers until the empty line.
                while True:
                    trailer = await reader.readline(_MAX_HEADER_BYTES)
                    if trailer in {b"\r\n", b"\n", b""}:
                        break
                break
            remaining = size
            while remaining > 0:
                chunk = await reader.read_some(min(remaining, 65536))
                if not chunk:
                    raise HTTPException(502, "Réponse HTTP tronquée")
                sink.feed(chunk)
                remaining -= len(chunk)
            crlf = await reader.read_exactly(1)
            if crlf == b"\r":
                if await reader.read_exactly(1) != b"\n":
                    raise HTTPException(502, "Réponse HTTP invalide (chunked)")
            elif crlf != b"\n":
                raise HTTPException(502, "Réponse HTTP invalide (chunked)")
        return sink.finish(), sink.out_len
    length_text = headers.get("content-length")
    if length_text is not None:
        try:
            length = int(length_text)
        except ValueError as exc:
            raise HTTPException(502, "Réponse HTTP invalide (Content-Length)") from exc
        if length < 0:
            raise HTTPException(502, "Réponse HTTP invalide (Content-Length)")
        if length > max_bytes:
            # Abort before reading a single body byte.
            raise HTTPException(413, "Réponse distante trop volumineuse")
        remaining = length
        while remaining > 0:
            chunk = await reader.read_some(min(remaining, 65536))
            if not chunk:
                raise HTTPException(502, "Réponse HTTP tronquée")
            sink.feed(chunk)
            remaining -= len(chunk)
        return sink.finish(), sink.out_len
    # Close-delimited body.
    while True:
        chunk = await reader.read_some(65536)
        if not chunk:
            break
        sink.feed(chunk)
    return sink.finish(), sink.out_len


def _build_request(
    target: _Target,
    headers: Optional[dict],
    params: Optional[dict],
    method: str = "GET",
    body: Optional[bytes] = None,
) -> bytes:
    path = quote(target.path, safe="/%:@!$&'()*+,;=~-._")
    query = target.query
    if params:
        extra = urlencode(params, doseq=True)
        query = f"{query}&{extra}" if query else extra
    if query:
        path = f"{path}?{quote(query, safe='/%:@!$&()*+,;=~-._?')}"
    lines = [
        f"{method} {path} HTTP/1.1",
        f"Host: {target.host_header}",
        "Accept-Encoding: gzip, deflate",
        "Connection: close",
    ]
    if body is not None:
        lines.append(f"Content-Length: {len(body)}")
    for name, value in (headers or {}).items():
        if name.lower() in _DROP_REQUEST_HEADERS:
            continue
        if not _HEADER_NAME_RE.match(name) or "\r" in value or "\n" in value:
            raise HTTPException(400, "En-tête de requête invalide")
        lines.append(f"{name}: {value}")
    head = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8", "surrogateescape")
    return head + (body or b"")


async def _fetch_once(
    target: _Target,
    headers: Optional[dict],
    params: Optional[dict],
    max_bytes: int,
    deadline: float,
    opener: Opener,
    method: str = "GET",
    body: Optional[bytes] = None,
    redirect_as_response: bool = False,
    body_writer=None,
) -> tuple:
    """One hop: connect to a validated IP.

    Returns (status, raw_headers, header_map, body, bytes_written);
    body is None on a redirect hop and b"" when streaming to ``body_writer``.

    Redirect bodies are not read (connection is closed instead), unless
    ``redirect_as_response`` asks for the 3xx itself as the final answer
    (webhook delivery: never follow, the receiver must answer directly).
    """
    last_error: Optional[Exception] = None
    reader = writer = None
    for ip in target.addresses:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise HTTPException(502, "Délai dépassé en récupérant l'URL")
        try:
            reader, writer = await opener(
                ip,
                target.port,
                target.use_tls,
                target.ascii_host,
                min(_CONNECT_TIMEOUT, remaining),
            )
            break
        except Exception as exc:  # try the next validated address
            last_error = exc
            reader = writer = None
    if writer is None:
        raise HTTPException(
            502, f"Impossible de se connecter à {target.ascii_host} : {last_error}"
        )
    try:
        writer.write(_build_request(target, headers, params, method, body))
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise HTTPException(502, "Délai dépassé en récupérant l'URL")
        await asyncio.wait_for(writer.drain(), remaining)

        buffered = _BufferedReader(reader, deadline)
        status_line = await buffered.readline(_MAX_HEADER_BYTES)
        match = re.match(rb"HTTP/\d\.\d\s+(\d{3})", status_line)
        if not match:
            raise HTTPException(502, "Réponse HTTP invalide")
        status = int(match.group(1))

        raw_headers: list = []
        header_map: dict = {}
        total = len(status_line)
        while True:
            line = await buffered.readline(_MAX_HEADER_BYTES)
            total += len(line)
            if total > _MAX_HEADER_BYTES:
                raise HTTPException(502, "Réponse HTTP invalide (en-têtes trop gros)")
            if line in {b"\r\n", b"\n", b""}:
                break
            name, sep, value = line.partition(b":")
            if not sep:
                raise HTTPException(502, "Réponse HTTP invalide (en-tête)")
            name_text = name.decode("latin-1").strip()
            value_text = value.decode("latin-1").strip()
            raw_headers.append((name_text, value_text))
            key = name_text.lower()
            header_map[key] = (
                f"{header_map[key]}, {value_text}" if key in header_map else value_text
            )

        if (
            status in _REDIRECT_STATUSES
            and header_map.get("location")
            and not redirect_as_response
        ):
            return status, raw_headers, header_map, None, 0
        if body_writer is not None and status >= 400:
            # Streaming callers only want a successful body on disk; an
            # error page is neither written nor buffered (the connection
            # is closed right after anyway).
            return status, raw_headers, header_map, b"", 0
        response_body, written = await _read_body(
            buffered,
            header_map,
            status,
            max_bytes,
            header_map.get("content-encoding", ""),
            writer=body_writer,
        )
        return status, raw_headers, header_map, response_body, written
    except HTTPException:
        raise
    except (asyncio.TimeoutError, TimeoutError) as exc:
        raise HTTPException(502, "Délai dépassé en récupérant l'URL") from exc
    except Exception as exc:
        raise HTTPException(
            502, f"Impossible de récupérer l'URL : {exc}"
        ) from exc
    finally:
        try:
            writer.close()
        except Exception:
            logger.debug("closing pinned connection failed", exc_info=True)


async def _get_public_url(
    url: str,
    *,
    timeout: float,
    headers: Optional[dict],
    params: Optional[dict],
    max_redirects: int,
    max_bytes: Optional[int],
    body_writer,
    _resolver: Optional[Resolver],
    _opener: Optional[Opener],
) -> tuple:
    """Shared GET loop. Returns (status, raw_headers, header_map, body,
    bytes_written, final_url); body is b"" when streaming to a writer."""
    cap = _default_max_bytes() if max_bytes is None else max_bytes
    opener = _opener or _open_default
    deadline = asyncio.get_running_loop().time() + timeout
    current = url
    current_headers = dict(headers or {})
    previous: Optional[_Target] = None
    for hop in range(max_redirects + 1):
        target = _Target(current)
        if previous is not None and (
            target.ascii_host != previous.ascii_host
            or (previous.use_tls and not target.use_tls)
        ):
            current_headers = {
                k: v
                for k, v in current_headers.items()
                if k.lower() not in _SENSITIVE_HEADERS
            }
        await _validate_and_resolve(target, _resolver)
        status, raw_headers, header_map, body, written = await _fetch_once(
            target,
            current_headers,
            params if hop == 0 else None,
            cap,
            deadline,
            opener,
            body_writer=body_writer,
        )
        if body is None:  # redirect
            if hop == max_redirects:
                raise HTTPException(502, "Trop de redirections HTTP")
            previous = target
            current = urljoin(current, header_map["location"])
            continue
        return status, raw_headers, header_map, body, written, current
    raise HTTPException(502, "Redirection HTTP invalide")


async def get_public_url(
    url: str,
    *,
    timeout: float = 15,
    headers: Optional[dict] = None,
    params: Optional[dict] = None,
    max_redirects: int = 5,
    max_bytes: Optional[int] = None,
    _resolver: Optional[Resolver] = None,
    _opener: Optional[Opener] = None,
) -> httpx.Response:
    """GET a public URL with the connection pinned to a validated IP.

    Every redirect hop is re-validated (scheme, port, DNS answers) and
    re-pinned. The body is streamed under a hard ``max_bytes`` cap
    (413 past it) and the whole exchange shares one ``timeout`` deadline.
    Returns an ``httpx.Response`` so existing callers keep working.
    The body is held in memory: for large downloads (audio episodes)
    use :func:`get_public_url_to_file` instead.
    """
    status, raw_headers, _header_map, body, _written, final_url = (
        await _get_public_url(
            url, timeout=timeout, headers=headers, params=params,
            max_redirects=max_redirects, max_bytes=max_bytes,
            body_writer=None, _resolver=_resolver, _opener=_opener,
        )
    )
    response_headers = [
        (name, value)
        for name, value in raw_headers
        if name.lower() not in _DROP_RESPONSE_HEADERS
    ]
    return httpx.Response(
        status,
        headers=response_headers,
        content=body,
        request=httpx.Request("GET", final_url),
    )


async def get_public_url_to_file(
    url: str,
    writer,
    *,
    timeout: float = 15,
    headers: Optional[dict] = None,
    max_redirects: int = 5,
    max_bytes: Optional[int] = None,
    _resolver: Optional[Resolver] = None,
    _opener: Optional[Opener] = None,
) -> tuple:
    """GET a public URL streaming the body to a binary ``writer``.

    Same SSRF pinning, redirect re-validation, decompressed-size cap
    and total deadline as :func:`get_public_url`, but the body never
    accumulates in memory: each chunk is written as it arrives, so a
    200 MiB episode costs one 64 KiB buffer, not 200 MiB of RAM.
    Returns (status, headers, bytes_written) with lower-cased header
    names. On an HTTP error status nothing is written and
    bytes_written is 0; on a cap/timeout failure the partial file is
    the caller's to discard.
    """
    status, _raw, header_map, _body, written, _final = await _get_public_url(
        url, timeout=timeout, headers=headers, params=None,
        max_redirects=max_redirects, max_bytes=max_bytes,
        body_writer=writer, _resolver=_resolver, _opener=_opener,
    )
    return status, header_map, written


async def post_public_url(
    url: str,
    body: bytes,
    *,
    timeout: float = 10,
    headers: Optional[dict] = None,
    max_bytes: int = 64 * 1024,
    _resolver: Optional[Resolver] = None,
    _opener: Optional[Opener] = None,
) -> httpx.Response:
    """POST to a public URL with the connection pinned to a validated IP.

    Same SSRF rules as :func:`get_public_url` (scheme/port/credentials,
    every DNS answer globally routable, no re-resolution), with two
    webhook-specific choices: redirects are *not* followed — a 3xx is
    returned as the final answer so a signed payload is never replayed to
    a second host — and the response body cap defaults to 64 KiB since
    only the status matters. Raises ``HTTPException`` on validation,
    connection or timeout failures; any HTTP status is returned.
    """
    target = _Target(url)
    await _validate_and_resolve(target, _resolver)
    deadline = asyncio.get_running_loop().time() + timeout
    status, raw_headers, _header_map, response_body, _written = await _fetch_once(
        target,
        headers,
        None,
        max_bytes,
        deadline,
        _opener or _open_default,
        method="POST",
        body=body,
        redirect_as_response=True,
    )
    response_headers = [
        (name, value)
        for name, value in raw_headers
        if name.lower() not in _DROP_RESPONSE_HEADERS
    ]
    return httpx.Response(
        status,
        headers=response_headers,
        content=response_body or b"",
        request=httpx.Request("POST", url),
    )
