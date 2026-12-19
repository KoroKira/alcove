import asyncio
import gzip
import socket

import pytest
from fastapi import HTTPException

from services.public_http import get_public_url, validate_public_url

PUBLIC_IP = "93.184.216.34"
PUBLIC_IP_2 = "8.8.8.8"


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/admin",
    "http://[::1]/",
    "http://169.254.169.254/latest/meta-data/",
    "ftp://example.com/file",
    "http://user:password@example.com/",
])
def test_rejects_non_public_urls(url):
    with pytest.raises(HTTPException):
        asyncio.run(validate_public_url(url))


def test_rejects_hostname_resolving_to_private_address(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.4", 80))],
    )
    with pytest.raises(HTTPException):
        asyncio.run(validate_public_url("http://internal.example/resource"))


# ── Fakes: DNS resolver + pinned-connection opener ──────────────────────────

class FakeReader:
    def __init__(self, data: bytes, chunk_size: int = 65536):
        self.data = data
        self.chunk_size = chunk_size
        self.served = 0

    async def read(self, n: int) -> bytes:
        end = min(len(self.data), self.served + min(n, self.chunk_size))
        chunk = self.data[self.served:end]
        self.served = end
        return chunk


class FakeWriter:
    def __init__(self):
        self.written = bytearray()
        self.closed = False

    def write(self, data: bytes):
        self.written += data

    async def drain(self):
        pass

    def close(self):
        self.closed = True


def make_resolver(answers):
    """answers: dict host -> [ips], or callable(host, call_no) -> [ips]."""
    calls = []

    async def resolver(host, port):
        calls.append((host, port))
        if callable(answers):
            return answers(host, len(calls))
        return answers[host]

    resolver.calls = calls
    return resolver


def make_opener(responses, chunk_size: int = 65536):
    """responses: list of raw HTTP response bytes, one per connection."""
    calls = []
    readers = []

    async def opener(ip, port, use_tls, server_hostname, timeout):
        calls.append({
            "ip": ip, "port": port, "tls": use_tls,
            "sni": server_hostname, "timeout": timeout,
        })
        reader = FakeReader(responses[len(calls) - 1], chunk_size)
        readers.append(reader)
        writer = FakeWriter()
        opener.writers.append(writer)
        return reader, writer

    opener.calls = calls
    opener.readers = readers
    opener.writers = []
    return opener


def http_response(body=b"hello", status=200, headers=None, chunked=False):
    lines = [f"HTTP/1.1 {status} X".encode()]
    for name, value in (headers or {}).items():
        lines.append(f"{name}: {value}".encode())
    if chunked:
        lines.append(b"Transfer-Encoding: chunked")
        payload = b"".join(
            f"{len(part):x}\r\n".encode() + part + b"\r\n"
            for part in [body[i:i + 4] for i in range(0, len(body), 4)] if part
        ) + b"0\r\n\r\n"
    else:
        lines.append(f"Content-Length: {len(body)}".encode())
        payload = body
    return b"\r\n".join(lines) + b"\r\n\r\n" + payload


def fetch(url, resolver, opener, **kwargs):
    return asyncio.run(get_public_url(url, _resolver=resolver, _opener=opener, **kwargs))


# ── Ports ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url", [
    "http://example.com:8080/",
    "https://example.com:22/",
    "http://example.com:2375/version",
    "https://example.com:8443/",
])
def test_rejects_non_standard_ports_before_dns(url):
    resolver = make_resolver({"example.com": [PUBLIC_IP]})
    opener = make_opener([http_response()])
    with pytest.raises(HTTPException) as exc:
        fetch(url, resolver, opener)
    assert exc.value.status_code == 400
    assert resolver.calls == []
    assert opener.calls == []


def test_extra_ports_env_widens_allowlist(monkeypatch):
    monkeypatch.setenv("PUBLIC_HTTP_EXTRA_PORTS", "8080")
    resolver = make_resolver({"example.com": [PUBLIC_IP]})
    opener = make_opener([http_response(b"ok")])
    resp = fetch("http://example.com:8080/x", resolver, opener)
    assert resp.content == b"ok"
    assert b"Host: example.com:8080" in opener.writers[0].written


# ── DNS rebinding / pinning ─────────────────────────────────────────────────

def test_connection_pinned_to_validated_ip_no_second_resolution():
    # Rebinding simulation: a second resolution would return a private IP
    # (TTL 0). The fetch must resolve once and connect to the validated IP.
    def answers(host, call_no):
        return [PUBLIC_IP] if call_no == 1 else ["10.0.0.1"]

    resolver = make_resolver(answers)
    opener = make_opener([http_response(b"pinned")])
    resp = fetch("https://example.com/page", resolver, opener)
    assert resp.content == b"pinned"
    assert len(resolver.calls) == 1
    assert opener.calls[0]["ip"] == PUBLIC_IP
    # TLS SNI / cert name and Host stay the original hostname.
    assert opener.calls[0]["sni"] == "example.com"
    assert opener.calls[0]["tls"] is True
    assert b"Host: example.com\r\n" in opener.writers[0].written
    assert opener.writers[0].written.startswith(b"GET /page HTTP/1.1")


def test_mixed_public_and_private_answers_rejected():
    resolver = make_resolver({"example.com": [PUBLIC_IP, "192.168.1.1"]})
    opener = make_opener([http_response()])
    with pytest.raises(HTTPException) as exc:
        fetch("http://example.com/", resolver, opener)
    assert exc.value.status_code == 400
    assert opener.calls == []


@pytest.mark.parametrize("url", [
    "http://[::ffff:127.0.0.1]/",
    "http://[::ffff:10.0.0.1]/",
    "http://0.0.0.0/",
    "http://100.64.0.1/",
])
def test_embedded_private_ip_literals_rejected(url):
    with pytest.raises(HTTPException):
        asyncio.run(validate_public_url(url))


def test_connect_failure_falls_back_to_next_validated_ip():
    resolver = make_resolver({"example.com": [PUBLIC_IP, PUBLIC_IP_2]})
    calls = []

    async def opener(ip, port, use_tls, server_hostname, timeout):
        calls.append(ip)
        if ip == PUBLIC_IP:
            raise ConnectionRefusedError("nope")
        return FakeReader(http_response(b"second")), FakeWriter()

    resp = fetch("http://example.com/", resolver, opener)
    assert resp.content == b"second"
    assert calls == [PUBLIC_IP, PUBLIC_IP_2]


# ── Redirects ────────────────────────────────────────────────────────────────

def test_redirect_to_private_address_rejected():
    resolver = make_resolver({
        "example.com": [PUBLIC_IP],
        "169.254.169.254": ["169.254.169.254"],
    })
    opener = make_opener([
        http_response(b"", status=302,
                      headers={"Location": "http://169.254.169.254/latest/meta-data/"}),
    ])
    with pytest.raises(HTTPException) as exc:
        fetch("http://example.com/", resolver, opener)
    assert exc.value.status_code == 400
    assert len(opener.calls) == 1  # never connected to the metadata IP


def test_redirect_to_forbidden_port_rejected():
    resolver = make_resolver({"example.com": [PUBLIC_IP]})
    opener = make_opener([
        http_response(b"", status=302,
                      headers={"Location": "http://example.com:2375/version"}),
    ])
    with pytest.raises(HTTPException) as exc:
        fetch("http://example.com/", resolver, opener)
    assert exc.value.status_code == 400
    assert len(opener.calls) == 1


def test_normal_redirect_followed_and_sensitive_headers_dropped():
    resolver = make_resolver({
        "example.com": [PUBLIC_IP],
        "other.example": [PUBLIC_IP_2],
    })
    opener = make_opener([
        http_response(b"", status=301,
                      headers={"Location": "https://other.example/final?x=1"}),
        http_response(b"final", headers={"Content-Type": "text/plain"}),
    ])
    resp = fetch(
        "http://example.com/start", resolver, opener,
        headers={"User-Agent": "test", "Authorization": "Bearer secret"},
    )
    assert resp.status_code == 200
    assert resp.text == "final"
    assert str(resp.url) == "https://other.example/final?x=1"
    assert opener.calls[1]["ip"] == PUBLIC_IP_2
    assert opener.calls[1]["sni"] == "other.example"
    second_request = opener.writers[1].written
    assert b"Authorization" not in second_request
    assert b"User-Agent: test" in second_request


def test_too_many_redirects_rejected():
    resolver = make_resolver({"example.com": [PUBLIC_IP]})
    opener = make_opener([
        http_response(b"", status=302, headers={"Location": "/loop"})
    ] * 10)
    with pytest.raises(HTTPException) as exc:
        fetch("http://example.com/", resolver, opener, max_redirects=3)
    assert exc.value.status_code == 502
    assert len(opener.calls) == 4


# ── Streaming size caps ──────────────────────────────────────────────────────

def test_content_length_over_cap_aborts_before_body():
    body = b"x" * 1_000_000
    resolver = make_resolver({"example.com": [PUBLIC_IP]})
    opener = make_opener([http_response(body)], chunk_size=1024)
    with pytest.raises(HTTPException) as exc:
        fetch("http://example.com/big", resolver, opener, max_bytes=10_000)
    assert exc.value.status_code == 413
    # Only header bytes were pulled from the socket, not the 1 MB body.
    assert opener.readers[0].served < 10_000


def test_chunked_body_over_cap_aborts_mid_stream():
    body = b"x" * 1_000_000
    resolver = make_resolver({"example.com": [PUBLIC_IP]})
    opener = make_opener([http_response(body, chunked=True)], chunk_size=1024)
    with pytest.raises(HTTPException) as exc:
        fetch("http://example.com/big", resolver, opener, max_bytes=10_000)
    assert exc.value.status_code == 413
    assert opener.readers[0].served < 100_000  # aborted early, not drained


def test_close_delimited_body_over_cap_aborts():
    raw = b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n\r\n" + b"x" * 500_000
    resolver = make_resolver({"example.com": [PUBLIC_IP]})
    opener = make_opener([raw], chunk_size=1024)
    with pytest.raises(HTTPException) as exc:
        fetch("http://example.com/big", resolver, opener, max_bytes=10_000)
    assert exc.value.status_code == 413
    assert opener.readers[0].served < 100_000


def test_gzip_bomb_capped_on_decompressed_size():
    bomb = gzip.compress(b"\0" * 5_000_000)
    assert len(bomb) < 50_000  # small on the wire, huge expanded
    resolver = make_resolver({"example.com": [PUBLIC_IP]})
    opener = make_opener([
        http_response(bomb, headers={"Content-Encoding": "gzip"})
    ])
    with pytest.raises(HTTPException) as exc:
        fetch("http://example.com/bomb", resolver, opener, max_bytes=100_000)
    assert exc.value.status_code == 413


def test_gzip_and_chunked_legitimate_body():
    payload = gzip.compress(b"bonjour le monde" * 100)
    resolver = make_resolver({"example.com": [PUBLIC_IP]})
    opener = make_opener([
        http_response(payload, headers={
            "Content-Encoding": "gzip",
            "Content-Type": "text/plain; charset=utf-8",
        }, chunked=True)
    ])
    resp = fetch("http://example.com/", resolver, opener, max_bytes=100_000)
    assert resp.text == "bonjour le monde" * 100
    assert "content-encoding" not in resp.headers


def test_body_exactly_at_cap_allowed():
    resolver = make_resolver({"example.com": [PUBLIC_IP]})
    opener = make_opener([http_response(b"x" * 10_000)])
    resp = fetch("http://example.com/", resolver, opener, max_bytes=10_000)
    assert len(resp.content) == 10_000


def test_slow_drip_hits_total_deadline():
    class SlowReader:
        async def read(self, n):
            await asyncio.sleep(5)
            return b"HTTP/1.1 200 OK\r\n\r\n"

    async def opener(ip, port, use_tls, server_hostname, timeout):
        return SlowReader(), FakeWriter()

    resolver = make_resolver({"example.com": [PUBLIC_IP]})
    with pytest.raises(HTTPException) as exc:
        fetch("http://example.com/", resolver, opener, timeout=0.2)
    assert exc.value.status_code == 502


def test_params_appended_to_query():
    resolver = make_resolver({"www.reddit.com": [PUBLIC_IP]})
    opener = make_opener([http_response(b"[]", headers={"Content-Type": "application/json"})])
    resp = fetch(
        "https://www.reddit.com/r/x/comments/1.json", resolver, opener,
        params={"raw_json": 1},
    )
    assert resp.json() == []
    assert opener.writers[0].written.startswith(
        b"GET /r/x/comments/1.json?raw_json=1 HTTP/1.1"
    )


# ── Lot E: streaming to file ────────────────────────────────────────────────

def test_get_public_url_to_file_streams_body():
    import io

    from services.public_http import get_public_url_to_file

    body = b"episode-bytes" * 5000
    resolver = make_resolver({"example.com": [PUBLIC_IP]})
    opener = make_opener(
        [http_response(body, headers={"Content-Type": "audio/mpeg"})],
        chunk_size=1024,
    )
    writer = io.BytesIO()
    status, headers, written = asyncio.run(get_public_url_to_file(
        "https://example.com/ep.mp3", writer,
        _resolver=resolver, _opener=opener, max_bytes=1024 * 1024,
    ))
    assert status == 200
    assert headers["content-type"] == "audio/mpeg"
    assert written == len(body)
    assert writer.getvalue() == body


def test_get_public_url_to_file_error_status_writes_nothing():
    import io

    from services.public_http import get_public_url_to_file

    resolver = make_resolver({"example.com": [PUBLIC_IP]})
    opener = make_opener([http_response(b"not found", status=404)])
    writer = io.BytesIO()
    status, _headers, written = asyncio.run(get_public_url_to_file(
        "https://example.com/ep.mp3", writer,
        _resolver=resolver, _opener=opener, max_bytes=1024,
    ))
    assert status == 404
    assert written == 0
    assert writer.getvalue() == b""


def test_get_public_url_to_file_cap_aborts():
    import io

    from services.public_http import get_public_url_to_file

    resolver = make_resolver({"example.com": [PUBLIC_IP]})
    opener = make_opener([http_response(b"x" * 100_000, chunked=True)],
                         chunk_size=1024)
    writer = io.BytesIO()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(get_public_url_to_file(
            "https://example.com/ep.mp3", writer,
            _resolver=resolver, _opener=opener, max_bytes=10_000,
        ))
    assert exc.value.status_code == 413
    assert len(writer.getvalue()) <= 10_000
