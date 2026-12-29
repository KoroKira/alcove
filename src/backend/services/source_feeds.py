"""Followed sources (#506): bounded fetch, RSS/Atom parsing, dedupe.

A source is a user-chosen RSS/Atom feed URL -- no platform scraping, no
external account, no paid service. A check is deliberately small and
bounded at every step so following N sources can never turn into an
unbounded feed reader or a cost proportional to the owner's library:

* **Sources per owner** (``MAX_SOURCES_PER_OWNER``): a hard cap enforced
  at creation (``application.source_feeds.create_source``).
* **Check frequency** (``MIN_CHECK_INTERVAL_HOURS``): the periodic
  poller never checks a source more often than this, success or
  failure -- a broken feed costs one failed check per interval, never
  a tight retry loop. "Check now" has its own, shorter cooldown
  (``MIN_MANUAL_CHECK_INTERVAL_SECONDS``, enforced in
  ``application.source_feeds.check_source_now``) so a fresh source can
  be tested without waiting out the periodic cadence, but still cannot
  be spammed.
* **Entries examined per check** (``MAX_ENTRIES_PER_CHECK``): parsing
  stops after this many items regardless of how many the feed lists.
* **Fetch size/time** (``MAX_FETCH_BYTES`` / ``FETCH_TIMEOUT_SECONDS`` /
  ``MAX_REDIRECTS``): passed straight through to
  ``services.public_http.get_public_url`` -- the same SSRF-hardened,
  pinned-IP fetch every other user-supplied-URL feature in Alcove uses
  (scheme/port/credentials checks, every DNS answer required public,
  redirects re-validated per hop, response streamed under a hard byte
  cap). This module adds nothing of its own on top of that fetch;
  see ``public_http`` for the full threat model.
* **Content-type** (``ALLOWED_CONTENT_TYPES``): only the XML/text types
  a feed actually is; anything else is rejected before parsing.
* **Digest size** (``DIGEST_MAX_ITEMS`` / ``DIGEST_SOURCE_MAX_ITEMS``):
  bounded, indexed reads -- see the ``source_entries`` indexes in the
  model -- never a scan over every entry the owner's sources hold.

Parsing is stdlib-only (``xml.etree.ElementTree``) and namespace-
agnostic (tags matched by local name), so RSS 2.0 and Atom both parse
without per-format branches. Nothing here ever renders feed HTML:
titles/summaries are stripped to plain text before they are stored.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from typing import Optional
from urllib.parse import urlparse

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.pad_model import PadStore
from database.models.source_feed_model import SourceEntryStore, SourceFeedStore
from services.provenance import canonical_url
from services.public_http import get_public_url

logger = logging.getLogger(__name__)

# ── Hard caps (#506), all deliberate -- see module docstring ───────────
MAX_SOURCES_PER_OWNER = 20
MIN_CHECK_INTERVAL_HOURS = 6
MIN_MANUAL_CHECK_INTERVAL_SECONDS = 300
MAX_ENTRIES_PER_CHECK = 20
MAX_FETCH_BYTES = 2 * 1024 * 1024
FETCH_TIMEOUT_SECONDS = 10.0
MAX_REDIRECTS = 3
MAX_TITLE_CHARS = 300
MAX_SUMMARY_CHARS = 500
DIGEST_MAX_ITEMS = 30
DIGEST_SOURCE_MAX_ITEMS = 20
POLL_BATCH_SIZE = 5
POLL_INTERVAL_SECONDS = 60.0

# Feeds are XML or, for a few misbehaving servers, plain text -- never
# HTML (a feed URL that serves a web page is not a feed) and never a
# binary type.
ALLOWED_CONTENT_TYPES = (
    "application/rss+xml", "application/atom+xml", "application/xml",
    "text/xml", "application/x-rss+xml", "text/plain",
)

_background: set[asyncio.Task] = set()


def source_feeds_enabled() -> bool:
    if os.getenv("ALCOVE_SOURCE_FEEDS_ENABLED", "true").strip().lower() == "false":
        return False
    # Import here: config reads env at import time and tests flip it.
    from config import ALCOVE_DEMO_MODE

    return not ALCOVE_DEMO_MODE


class FeedParseError(ValueError):
    """The fetched body is not a feed this parser understands."""


@dataclass
class FeedEntry:
    guid: str
    link: str
    title: str
    summary: str
    published_at: Optional[datetime]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(el, names: tuple) -> str:
    for child in el:
        if _local(child.tag) in names and (child.text or "").strip():
            return child.text.strip()
    return ""


def _strip_html(text: str, limit: int) -> str:
    """Plain-text excerpt: tags dropped, entities unescaped, bounded.

    Belt-and-braces: the frontend renders this as plain text (React
    escapes text nodes), but a feed item's description/content is
    normally itself HTML, and nothing here should ever carry a tag.
    """
    stripped = re.sub(r"<[^>]+>", " ", text or "")
    return unescape(" ".join(stripped.split()))[:limit]


def _entry_link(item) -> str:
    """RSS: ``<link>text</link>``. Atom: ``<link href="..." rel="..."/>``,
    preferring ``rel="alternate"`` (or no ``rel``, the Atom default) over
    e.g. ``rel="enclosure"``."""
    best = ""
    for child in item:
        if _local(child.tag) != "link":
            continue
        href = child.get("href")
        if href:
            rel = (child.get("rel") or "alternate").lower()
            if rel == "alternate" or not best:
                best = href
        elif (child.text or "").strip() and not best:
            best = child.text.strip()
    return best


def _parse_date(raw: str) -> Optional[datetime]:
    if not raw:
        return None
    dt = None
    try:
        dt = parsedate_to_datetime(raw)
    except (TypeError, ValueError, OverflowError):
        try:
            dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _host_title(url: str) -> str:
    return (urlparse(url).netloc or url)[:MAX_TITLE_CHARS]


def parse_feed(raw: bytes) -> list[FeedEntry]:
    """RSS 2.0 / Atom entries, in document order, bounded to
    ``MAX_ENTRIES_PER_CHECK`` regardless of how many the feed lists.

    Raises :class:`FeedParseError` on unparsable XML; never raises on a
    merely odd-but-valid feed (missing dates, missing summaries...).
    """
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as error:
        raise FeedParseError(f"flux illisible : {error}") from error
    container = next(
        (el for el in root.iter() if _local(el.tag) in ("channel", "feed")), root)
    entries: list[FeedEntry] = []
    for item in container:
        if _local(item.tag) not in ("item", "entry"):
            continue
        link = _entry_link(item)
        guid = _child_text(item, ("guid", "id")) or link
        if not guid:
            continue  # nothing stable to dedupe on -- never guess one
        title = _strip_html(_child_text(item, ("title",)), MAX_TITLE_CHARS)
        summary = _strip_html(
            _child_text(item, ("description", "summary", "subtitle", "encoded")),
            MAX_SUMMARY_CHARS,
        )
        published_at = _parse_date(
            _child_text(item, ("pubdate", "published", "updated", "date")))
        entries.append(FeedEntry(
            guid=guid[:600], link=link,
            title=title or (_host_title(link) if link else "Sans titre"),
            summary=summary, published_at=published_at,
        ))
        if len(entries) >= MAX_ENTRIES_PER_CHECK:
            break
    return entries


def _content_type_allowed(headers) -> bool:
    content_type = (headers.get("content-type") or "").split(";")[0].strip().lower()
    if not content_type:
        # Some servers omit it; the XML parse itself fails safely if the
        # body is not actually a feed.
        return True
    return content_type in ALLOWED_CONTENT_TYPES


async def _persist_entry(
    session: AsyncSession, source: SourceFeedStore, entry: FeedEntry,
) -> str:
    """Store one parsed entry, deduplicated. Returns "new", "duplicate"
    or "seen" (already stored by an earlier check -- not re-inserted,
    not re-counted)."""
    already_seen = (await session.execute(
        select(SourceEntryStore.id).where(
            SourceEntryStore.source_id == source.id,
            SourceEntryStore.guid == entry.guid,
        ).limit(1)
    )).scalar_one_or_none()
    if already_seen is not None:
        return "seen"

    canon = canonical_url(entry.link) if entry.link else None
    duplicate_reason: Optional[str] = None
    duplicate_pad_id = None
    if entry.link:
        # Bounded, indexed exact-URL lookup against the owner's own
        # pads (ix_pads_owner_source_url) -- including capture-inbox
        # pads, which are plain pads -- never a scan proportional to
        # the library. Exact match only (raw link, then the feed
        # entry's canonical form): an accepted, documented limit, not
        # a fuzzy/semantic dedupe.
        candidates = {entry.link}
        if canon:
            candidates.add(canon)
        match = (await session.execute(
            select(PadStore.id).where(
                PadStore.owner_id == source.owner_id,
                PadStore.deleted_at.is_(None),
                PadStore.source_url.in_(candidates),
            ).limit(1)
        )).scalar_one_or_none()
        if match is not None:
            duplicate_reason = "existing_pad"
            duplicate_pad_id = match

    row = SourceEntryStore(
        source_id=source.id, owner_id=source.owner_id, guid=entry.guid,
        canonical_url=canon, title=entry.title[:MAX_TITLE_CHARS],
        summary=entry.summary or None, published_at=entry.published_at,
        status="duplicate" if duplicate_reason else "new",
        duplicate_reason=duplicate_reason, duplicate_pad_id=duplicate_pad_id,
    )
    session.add(row)
    try:
        await session.flush()
    except IntegrityError:
        # Lost a race against a concurrent check of the same source for
        # the same guid (unique source_id+guid) -- the other write wins.
        await session.rollback()
        return "seen"
    return "duplicate" if duplicate_reason else "new"


def _short_fetch_error(exc: HTTPException) -> str:
    # public_http's HTTPException.detail strings are already written to
    # be shown to the user (no hostname/IP/traceback) -- see its module
    # docstring -- so they are reused verbatim here, just bounded.
    return str(exc.detail)[:200]


async def check_source(
    session: AsyncSession, source: SourceFeedStore, *, now: Optional[datetime] = None,
) -> dict:
    """One bounded check: fetch, parse, dedupe, persist, reschedule.

    Never raises: any failure (SSRF-blocked, timeout, bad content-type,
    unparsable XML, anything unexpected) is recorded as
    ``last_check_error`` -- a short, user-safe reason, never a raw
    exception/traceback -- and the source is rescheduled exactly like a
    successful check, so a broken feed never gets retried more often
    than a healthy one. Commits.
    """
    now = now or datetime.now(timezone.utc)
    new_count = duplicate_count = 0
    error: Optional[str] = None
    entries: list[FeedEntry] = []
    try:
        response = await get_public_url(
            source.url, timeout=FETCH_TIMEOUT_SECONDS, max_redirects=MAX_REDIRECTS,
            max_bytes=MAX_FETCH_BYTES,
        )
        if response.status_code != 200:
            error = f"HTTP {response.status_code}"
        elif not _content_type_allowed(response.headers):
            error = "type de contenu inattendu (XML/texte attendu)"
        else:
            entries = parse_feed(response.content)
    except HTTPException as exc:
        error = _short_fetch_error(exc)
    except FeedParseError as exc:
        error = str(exc)[:200]
    except Exception:
        logger.exception("Source check failed for source %s", source.id)
        error = "erreur inattendue"

    for entry in entries:
        outcome = await _persist_entry(session, source, entry)
        if outcome == "new":
            new_count += 1
        elif outcome == "duplicate":
            duplicate_count += 1

    source.last_checked_at = now
    source.next_check_at = now + timedelta(hours=MIN_CHECK_INTERVAL_HOURS)
    source.last_check_ok = error is None
    source.last_check_error = error
    source.last_new_count = new_count
    source.last_duplicate_count = duplicate_count
    await session.commit()
    return {"new": new_count, "duplicate": duplicate_count, "error": error}


async def _due_sources(session: AsyncSession, now: datetime) -> list:
    return (await session.execute(
        select(SourceFeedStore).where(
            SourceFeedStore.enabled.is_(True),
            (SourceFeedStore.next_check_at.is_(None))
            | (SourceFeedStore.next_check_at <= now),
        ).order_by(SourceFeedStore.next_check_at.asc().nullsfirst())
        .limit(POLL_BATCH_SIZE)
    )).scalars().all()


async def check_due_sources(session: AsyncSession) -> int:
    """One bounded batch of due, enabled sources. Returns count checked."""
    now = datetime.now(timezone.utc)
    due = await _due_sources(session, now)
    for source in due:
        await check_source(session, source, now=now)
    return len(due)


async def run_source_check_poller() -> None:
    """Resume due source checks (incl. after a restart) until cancelled.

    Same shape as ``services.webhooks.run_delivery_poller``: a plain
    asyncio loop started from the app lifespan, one bounded batch per
    tick, failures logged and never fatal to the loop.
    """
    from database.database import async_session

    while True:
        try:
            async with async_session() as session:
                await check_due_sources(session)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Source feed poll failed")
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
