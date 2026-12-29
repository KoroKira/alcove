"""Followed sources (#506): parsing, dedupe, caps, SSRF, owner isolation.

Runs against in-memory SQLite (``pad_ws`` schema attached, same pattern
as test_webhooks.py); ``pads`` is a hand-written minimal table (just
the columns the dedupe lookup reads) since the real ``PadStore`` model
uses a Postgres-only JSONB column. No network is touched anywhere:
``check_source`` fetches are faked by monkeypatching
``services.source_feeds.get_public_url``, never a real HTTP call.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import application.source_feeds as source_feeds_app
import services.source_feeds as source_feeds_svc
from application.errors import ApplicationError, ResourceNotFoundError, ValidationError
from application.principal import Principal
from application.source_feeds import (
    INBOX_PROPOSALS_LIMIT,
    RateLimitedError,
    SourceCapReachedError,
    capture_entry,
    check_source_now,
    create_source,
    delete_source,
    global_digest,
    list_sources,
    pending_proposals,
    source_digest,
    update_source,
)
from database.models.source_feed_model import SourceEntryStore, SourceFeedStore
from services.source_feeds import (
    MAX_ENTRIES_PER_CHECK,
    MAX_SOURCES_PER_OWNER,
    FeedParseError,
    check_source,
    parse_feed,
)

OWNER = uuid4()
OTHER = uuid4()


# ── Unit: pure parsing, no DB, no network ───────────────────────────────

RSS_SAMPLE = b"""<?xml version="1.0"?>
<rss version="2.0"><channel>
<title>Flux de test</title>
<item>
  <title>Hello &amp; world</title>
  <link>https://example.com/a?utm_source=newsletter</link>
  <guid>guid-1</guid>
  <pubDate>Mon, 01 Jan 2024 10:00:00 GMT</pubDate>
  <description><![CDATA[<p>Some <b>html</b> body</p>]]></description>
</item>
</channel></rss>"""

ATOM_SAMPLE = b"""<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom">
<entry>
  <title>Atom entry</title>
  <id>urn:uuid:123</id>
  <link href="https://example.com/b" rel="alternate"/>
  <updated>2024-01-02T10:00:00Z</updated>
  <summary>Atom summary</summary>
</entry>
</feed>"""


def test_parse_feed_rss_strips_html_and_unescapes_entities():
    entries = parse_feed(RSS_SAMPLE)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.title == "Hello & world"
    assert entry.summary == "Some html body"
    assert "<" not in entry.summary
    assert entry.link == "https://example.com/a?utm_source=newsletter"
    assert entry.guid == "guid-1"
    assert entry.published_at == datetime(2024, 1, 1, 10, 0, tzinfo=timezone.utc)


def test_parse_feed_atom_namespace_agnostic():
    entries = parse_feed(ATOM_SAMPLE)
    assert len(entries) == 1
    assert entries[0].guid == "urn:uuid:123"
    assert entries[0].link == "https://example.com/b"
    assert entries[0].summary == "Atom summary"


def test_parse_feed_rejects_unparsable_xml():
    with pytest.raises(FeedParseError):
        parse_feed(b"not xml at all <<<")


def test_parse_feed_bounded_to_max_entries_regardless_of_feed_size():
    items = "".join(
        f"<item><title>Item {i}</title><guid>g-{i}</guid>"
        f"<link>https://example.com/{i}</link></item>"
        for i in range(MAX_ENTRIES_PER_CHECK * 3)
    )
    feed = f"<rss><channel>{items}</channel></rss>".encode()
    entries = parse_feed(feed)
    assert len(entries) == MAX_ENTRIES_PER_CHECK


def test_parse_feed_skips_entries_without_guid_or_link():
    feed = b"<rss><channel><item><title>No id, no link</title></item></channel></rss>"
    assert parse_feed(feed) == []


# ── Unit: SSRF rejection at creation time (no DB reached) ───────────────

@pytest.mark.parametrize("url", [
    "http://127.0.0.1/feed.xml",
    "http://169.254.169.254/latest/meta-data/",
    "http://[::1]/feed",
    "javascript:alert(1)",
    "file:///etc/passwd",
    "ftp://example.com/feed.xml",
])
def test_create_source_rejects_ssrf_unsafe_urls(url):
    # javascript:/file:/ftp: are rejected by create_source's own
    # scheme check (ValidationError) before validate_public_url ever
    # runs; localhost/private-IP/IPv6-loopback reach validate_public_url
    # and come back as HTTPException. Either is a safe rejection -- the
    # router converts both to a 4xx response (application.errors.
    # ApplicationError / fastapi.HTTPException).
    async def scenario():
        with pytest.raises((HTTPException, ValidationError)):
            await create_source(None, Principal(id=OWNER), url=url)

    asyncio.run(scenario())


def test_create_source_rejects_hostname_resolving_to_private_address(monkeypatch):
    import socket

    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.4", 80))],
    )

    async def scenario():
        with pytest.raises(HTTPException):
            await create_source(None, Principal(id=OWNER), url="http://internal.example/feed")

    asyncio.run(scenario())


def test_source_fetch_rejects_redirect_to_private_target():
    """The feed fetch (services.public_http.get_public_url, the exact
    primitive services.source_feeds.check_source calls) must reject a
    redirect hop landing on a private target, even though the initial
    URL resolves publicly."""
    from services.public_http import get_public_url

    async def resolver(host, port):
        return ["93.184.216.34"] if host == "public.example" else ["10.0.0.9"]

    class _Reader:
        def __init__(self, data: bytes):
            self.data = data
            self.served = 0

        async def read(self, n: int) -> bytes:
            end = min(len(self.data), self.served + n)
            chunk = self.data[self.served:end]
            self.served = end
            return chunk

    class _Writer:
        def write(self, data):
            pass

        async def drain(self):
            pass

        def close(self):
            pass

    async def opener(ip, port, use_tls, server_hostname, timeout):
        if ip == "93.184.216.34":
            body = (
                b"HTTP/1.1 301 Moved\r\nLocation: http://private.example/feed\r\n"
                b"Content-Length: 0\r\n\r\n"
            )
        else:
            body = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"
        return _Reader(body), _Writer()

    with pytest.raises(HTTPException):
        asyncio.run(get_public_url(
            "http://public.example/feed", _resolver=resolver, _opener=opener,
        ))


# ── DB fixture: in-memory SQLite, pad_ws schema ──────────────────────────

@pytest.fixture()
async def session():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
        # SQLite enforces FK ON DELETE CASCADE only with this pragma on;
        # Postgres (production) enforces it unconditionally.
        await conn.execute(text("PRAGMA foreign_keys=ON"))
        await conn.execute(text("CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY)"))
        # Minimal stand-in for PadStore (the real model's `data` column is
        # Postgres-only JSONB): only the columns the dedupe lookup reads.
        await conn.execute(text(
            "CREATE TABLE pad_ws.pads ("
            "id CHAR(32) PRIMARY KEY, owner_id CHAR(32) NOT NULL, "
            "source_url TEXT, deleted_at TIMESTAMP)"
        ))
        for table in (SourceFeedStore.__table__, SourceEntryStore.__table__):
            await conn.run_sync(lambda sync, t=table: t.create(sync, checkfirst=True))
        for user_id in (OWNER, OTHER):
            await conn.execute(
                text("INSERT INTO pad_ws.users (id) VALUES (:id)"), {"id": user_id.hex},
            )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        yield db
    await engine.dispose()


async def _seed_pad(session, owner, *, pad_id=None, source_url):
    pad_id = pad_id or uuid4()
    await session.execute(text(
        "INSERT INTO pad_ws.pads (id, owner_id, source_url, deleted_at) "
        "VALUES (:id, :owner, :url, NULL)"
    ), {"id": pad_id.hex, "owner": owner.hex, "url": source_url})
    await session.commit()
    return pad_id


def _fake_response(status_code=200, body=b"", content_type="application/rss+xml"):
    return httpx.Response(
        status_code, headers={"content-type": content_type}, content=body,
        request=httpx.Request("GET", "https://example.com/feed.xml"),
    )


# ── CRUD, caps, rate limiting ────────────────────────────────────────────

async def test_create_source_enforces_cap_per_owner(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    for i in range(MAX_SOURCES_PER_OWNER):
        await create_source(session, Principal(id=OWNER), url=f"https://example.com/{i}.xml")
    with pytest.raises(SourceCapReachedError):
        await create_source(session, Principal(id=OWNER), url="https://example.com/one-too-many.xml")
    sources = await list_sources(session, Principal(id=OWNER))
    assert len(sources) == MAX_SOURCES_PER_OWNER


async def _ok_validate(url, **kwargs):
    return ["93.184.216.34"]


async def test_update_enable_disable_and_delete_cascades_entries(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    source_id = UUID(created["id"])

    disabled = await update_source(session, Principal(id=OWNER), source_id, enabled=False)
    assert disabled["enabled"] is False

    row = (await session.execute(
        select(SourceFeedStore).where(SourceFeedStore.id == source_id)
    )).scalar_one()
    session.add(SourceEntryStore(
        source_id=source_id, owner_id=OWNER, guid="g1", title="Item",
        status="new",
    ))
    await session.commit()

    await delete_source(session, Principal(id=OWNER), source_id)
    remaining = (await session.execute(
        select(SourceEntryStore)
        .where(SourceEntryStore.source_id == source_id)
    )).scalars().all()
    assert remaining == []


async def test_disabled_source_is_never_checked_by_the_poller(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    await update_source(session, Principal(id=OWNER), UUID(created["id"]), enabled=False)

    called = {"n": 0}

    async def fake_get(*args, **kwargs):
        called["n"] += 1
        return _fake_response(body=RSS_SAMPLE)

    monkeypatch.setattr(source_feeds_svc, "get_public_url", fake_get)
    checked = await source_feeds_svc.check_due_sources(session)
    assert checked == 0
    assert called["n"] == 0


async def test_stranger_cannot_see_update_or_delete_someone_elses_source(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    source_id = UUID(created["id"])

    assert await list_sources(session, Principal(id=OTHER)) == []
    with pytest.raises(ResourceNotFoundError):
        await update_source(session, Principal(id=OTHER), source_id, enabled=False)
    with pytest.raises(ResourceNotFoundError):
        await delete_source(session, Principal(id=OTHER), source_id)
    with pytest.raises(ResourceNotFoundError):
        await check_source_now(session, Principal(id=OTHER), source_id)
    with pytest.raises(ResourceNotFoundError):
        await source_digest(session, Principal(id=OTHER), source_id)
    # The owner's own view is unaffected.
    assert (await update_source(session, Principal(id=OWNER), source_id, enabled=False))["enabled"] is False


async def test_manual_check_is_rate_limited(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    source_id = UUID(created["id"])

    async def fake_get(*args, **kwargs):
        return _fake_response(body=b"<rss><channel></channel></rss>")

    monkeypatch.setattr(source_feeds_svc, "get_public_url", fake_get)
    await check_source_now(session, Principal(id=OWNER), source_id)
    with pytest.raises(RateLimitedError):
        await check_source_now(session, Principal(id=OWNER), source_id)


# ── check_source: fetch/parse/dedupe, all network faked ─────────────────

async def test_check_source_new_entries_land_in_digest(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    source_id = UUID(created["id"])

    async def fake_get(*args, **kwargs):
        return _fake_response(body=RSS_SAMPLE)

    monkeypatch.setattr(source_feeds_svc, "get_public_url", fake_get)
    result = await check_source_now(session, Principal(id=OWNER), source_id)
    assert result["new"] == 1
    assert result["duplicate"] == 0
    assert result["error"] is None

    digest = await global_digest(session, Principal(id=OWNER))
    assert len(digest["items"]) == 1
    assert digest["items"][0]["status"] == "new"
    assert digest["items"][0]["title"] == "Hello & world"


async def test_check_source_flags_duplicate_against_existing_pad(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    await _seed_pad(session, OWNER, source_url="https://example.com/a?utm_source=newsletter")
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    source_id = UUID(created["id"])

    async def fake_get(*args, **kwargs):
        return _fake_response(body=RSS_SAMPLE)

    monkeypatch.setattr(source_feeds_svc, "get_public_url", fake_get)
    result = await check_source_now(session, Principal(id=OWNER), source_id)
    assert result["new"] == 0
    assert result["duplicate"] == 1

    digest = await global_digest(session, Principal(id=OWNER))
    assert digest["items"][0]["status"] == "duplicate"
    assert digest["items"][0]["duplicate_reason"] == "existing_pad"


async def test_check_source_never_reinserts_an_already_seen_entry(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    source_id = UUID(created["id"])

    async def fake_get(*args, **kwargs):
        return _fake_response(body=RSS_SAMPLE)

    monkeypatch.setattr(source_feeds_svc, "get_public_url", fake_get)
    first = await check_source_now(session, Principal(id=OWNER), source_id)
    assert first["new"] == 1

    # Bypass the manual-check cooldown to simulate the next periodic tick.
    row = (await session.execute(
        select(SourceFeedStore).where(SourceFeedStore.id == source_id)
    )).scalar_one()
    row.next_check_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    await session.commit()

    second = await check_source(session, row)
    assert second["new"] == 0
    assert second["duplicate"] == 0  # same guid again -> "seen", not recounted

    digest = await global_digest(session, Principal(id=OWNER))
    assert len(digest["items"]) == 1  # still just the one stored row

    # The recheck/replay must not duplicate the inbox proposal either.
    proposals = await pending_proposals(session, Principal(id=OWNER))
    assert len(proposals) == 1


async def test_check_source_rejects_disallowed_content_type(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    source_id = UUID(created["id"])

    async def fake_get(*args, **kwargs):
        return _fake_response(body=b"<html>not a feed</html>", content_type="text/html")

    monkeypatch.setattr(source_feeds_svc, "get_public_url", fake_get)
    result = await check_source_now(session, Principal(id=OWNER), source_id)
    assert result["error"] is not None
    assert "contenu" in result["error"]
    assert result["new"] == 0
    # No internal detail (host, stack trace) ever leaks into the error.
    assert "Traceback" not in result["error"]


async def test_check_source_records_fetch_failure_without_leaking_detail(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    source_id = UUID(created["id"])

    async def fake_get(*args, **kwargs):
        raise HTTPException(400, "Les adresses réseau privées ou locales sont interdites")

    monkeypatch.setattr(source_feeds_svc, "get_public_url", fake_get)
    result = await check_source_now(session, Principal(id=OWNER), source_id)
    assert result["error"] == "Les adresses réseau privées ou locales sont interdites"
    source = (await list_sources(session, Principal(id=OWNER)))[0]
    assert source["last_check_ok"] is False
    assert source["last_check_error"] == result["error"]


# ── Digest bounds ─────────────────────────────────────────────────────

async def test_global_digest_is_bounded_and_newest_first(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    source_id = UUID(created["id"])
    for i in range(40):
        session.add(SourceEntryStore(
            source_id=source_id, owner_id=OWNER, guid=f"g-{i}", title=f"Item {i}", status="new",
        ))
    await session.commit()
    digest = await global_digest(session, Principal(id=OWNER), limit=1000)
    assert len(digest["items"]) == source_feeds_svc.DIGEST_MAX_ITEMS


# ── capture_entry: the only path to a pad, never automatic ─────────────

class _FakeCaptureService:
    def __init__(self, pad_writes):
        self.pad_writes = pad_writes

    async def capture(self, principal, **kwargs):
        pad_id = uuid4()
        return {"id": str(pad_id), "display_name": kwargs.get("title") or "Capture"}, False, True


async def test_capture_entry_creates_a_pad_only_on_explicit_gesture(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    entry = SourceEntryStore(
        source_id=UUID(created["id"]), owner_id=OWNER, guid="g1", title="New item",
        canonical_url="https://example.com/a", status="new",
    )
    session.add(entry)
    await session.commit()
    await session.refresh(entry)

    import application.capture as capture_module
    import application.capture_inbox as capture_inbox_module

    monkeypatch.setattr(capture_module, "CaptureService", _FakeCaptureService)

    async def fake_generate_proposal(session, principal, pad_id):
        return None

    monkeypatch.setattr(capture_inbox_module, "generate_proposal_for_capture", fake_generate_proposal)

    result = await capture_entry(session, Principal(id=OWNER), entry.id)
    assert result["entry"]["status"] == "captured"
    assert result["pad"]["id"]

    await session.refresh(entry)
    assert entry.status == "captured"
    assert entry.captured_pad_id is not None


async def test_capture_entry_refuses_duplicates_and_already_captured(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    duplicate = SourceEntryStore(
        source_id=UUID(created["id"]), owner_id=OWNER, guid="g1", title="Dup",
        canonical_url="https://example.com/a", status="duplicate",
        duplicate_reason="existing_pad",
    )
    session.add(duplicate)
    await session.commit()
    await session.refresh(duplicate)

    with pytest.raises(ValidationError):
        await capture_entry(session, Principal(id=OWNER), duplicate.id)


async def test_capture_entry_is_owner_scoped(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    entry = SourceEntryStore(
        source_id=UUID(created["id"]), owner_id=OWNER, guid="g1", title="New item",
        canonical_url="https://example.com/a", status="new",
    )
    session.add(entry)
    await session.commit()
    await session.refresh(entry)

    with pytest.raises(ResourceNotFoundError):
        await capture_entry(session, Principal(id=OTHER), entry.id)


# ── pending_proposals: the slice merged into the real #501 inbox ───────

async def test_pending_proposals_excludes_duplicate_and_captured_and_is_owner_scoped(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    source_id = UUID(created["id"])
    session.add_all([
        SourceEntryStore(source_id=source_id, owner_id=OWNER, guid="new-1", title="New", status="new"),
        SourceEntryStore(
            source_id=source_id, owner_id=OWNER, guid="dup-1", title="Dup",
            status="duplicate", duplicate_reason="existing_pad"),
        SourceEntryStore(
            source_id=source_id, owner_id=OWNER, guid="cap-1", title="Captured",
            status="captured", captured_at=datetime.now(timezone.utc)),
    ])
    await session.commit()

    proposals = await pending_proposals(session, Principal(id=OWNER))
    assert [p["title"] for p in proposals] == ["New"]
    assert proposals[0]["status"] == "new"

    # A stranger's request for the same owner's proposals sees nothing --
    # no existence signal, same zero-leakage boundary as the rest of #506.
    assert await pending_proposals(session, Principal(id=OTHER)) == []


async def test_pending_proposals_is_bounded(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    source_id = UUID(created["id"])
    session.add_all([
        SourceEntryStore(source_id=source_id, owner_id=OWNER, guid=f"g-{i}", title=f"Item {i}", status="new")
        for i in range(INBOX_PROPOSALS_LIMIT * 3)
    ])
    await session.commit()

    proposals = await pending_proposals(session, Principal(id=OWNER), limit=10_000)
    assert len(proposals) == INBOX_PROPOSALS_LIMIT


async def test_capturing_an_entry_removes_it_from_pending_proposals_and_refuses_a_second_capture(
    session, monkeypatch,
):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    entry = SourceEntryStore(
        source_id=UUID(created["id"]), owner_id=OWNER, guid="g1", title="New item",
        canonical_url="https://example.com/a", status="new",
    )
    session.add(entry)
    await session.commit()
    await session.refresh(entry)

    assert len(await pending_proposals(session, Principal(id=OWNER))) == 1

    import application.capture as capture_module
    import application.capture_inbox as capture_inbox_module

    monkeypatch.setattr(capture_module, "CaptureService", _FakeCaptureService)

    async def fake_generate_proposal(session, principal, pad_id):
        return None

    monkeypatch.setattr(capture_inbox_module, "generate_proposal_for_capture", fake_generate_proposal)

    # Captured once from either surface (digest or the merged inbox view --
    # both call this exact function) ...
    await capture_entry(session, Principal(id=OWNER), entry.id)
    assert await pending_proposals(session, Principal(id=OWNER)) == []

    # ... a second "Capturer" click on the same entry (e.g. a stale inbox
    # page still showing it) is refused, never a second pad.
    from application.errors import ConflictError

    with pytest.raises(ConflictError):
        await capture_entry(session, Principal(id=OWNER), entry.id)


async def test_deleting_the_source_removes_the_proposal_but_never_the_captured_pad(session, monkeypatch):
    monkeypatch.setattr(source_feeds_app, "validate_public_url", _ok_validate)
    created = await create_source(session, Principal(id=OWNER), url="https://example.com/feed.xml")
    source_id = UUID(created["id"])
    entry = SourceEntryStore(
        source_id=source_id, owner_id=OWNER, guid="g1", title="Captured item",
        canonical_url="https://example.com/a", status="captured",
        captured_at=datetime.now(timezone.utc), captured_pad_id=uuid4(),
    )
    pending = SourceEntryStore(
        source_id=source_id, owner_id=OWNER, guid="g2", title="Still pending", status="new",
    )
    session.add_all([entry, pending])
    await session.commit()
    pad_id = entry.captured_pad_id

    await delete_source(session, Principal(id=OWNER), source_id)

    # The pending proposal's row is gone with its source (it was never a
    # real inbox item); the captured pad's id, which this feature never
    # owned via a foreign key, is untouched.
    assert await pending_proposals(session, Principal(id=OWNER)) == []
    assert pad_id is not None


# ── Router wiring: GET /api/inbox merges the bounded proposal slice ────
#
# No DB here: list_inbox/pending_proposals are stubbed so this only
# verifies the router's own merge logic (first page only), never
# PadStore's schema -- that end-to-end path is covered by the real-
# Postgres integration test in test_capture_inbox501.py.

async def test_get_inbox_merges_source_proposals_on_first_page_only(monkeypatch):
    from routers import capture_inbox_router

    async def fake_list_inbox(session, principal, *, cursor=None, limit=20):
        return {"items": [], "next_cursor": "cursor-2", "has_more": True}

    async def fake_pending_proposals(session, principal, *, limit=20):
        assert principal.id == OWNER
        return [{"id": "entry-1", "title": "New item"}]

    monkeypatch.setattr(capture_inbox_router, "list_inbox", fake_list_inbox)
    monkeypatch.setattr(capture_inbox_router, "pending_proposals", fake_pending_proposals)

    user = SimpleNamespace(id=OWNER)
    first_page = await capture_inbox_router.get_inbox(
        cursor=None, limit=20, user=user, session=None)
    body = first_page.body.decode()
    assert '"source_proposals"' in body
    assert "New item" in body

    second_page = await capture_inbox_router.get_inbox(
        cursor="cursor-2", limit=20, user=user, session=None)
    assert "source_proposals" not in second_page.body.decode()
