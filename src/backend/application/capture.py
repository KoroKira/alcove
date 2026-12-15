"""Zero-friction capture: turn a URL and/or a text snippet into a pad.

One entry point shared by every capture surface (browser extension,
bookmarklet page, PWA share target, scripts): the caller sends whatever it
has — a page URL, a selection, a shared text — and gets a private document
pad back. When only a URL is given, the page is fetched and extracted with
the same public-URL pipeline as ``POST /api/ingest/web`` (SSRF-guarded);
when text is given it is kept verbatim and no fetch happens, so capturing
a selection never re-downloads the page.

Auth is NOT handled here: the HTTP boundary requires the narrow
``capture:write`` scope (or a browser session). This service only builds
the pad through :class:`PadWriteService`, so audit, idempotency, tags and
provenance (``source_url`` / ``source_type`` / ``ingested_at``) behave
exactly like every other pad creation.
"""

from __future__ import annotations

import re
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import urlparse

from application.errors import ValidationError
from application.pad_writes import PadWriteService
from application.principal import Principal

MAX_CAPTURE_TEXT = 200_000
MAX_CAPTURE_TITLE = 100

_URL_RE = re.compile(r"https?://[^\s<>\"']+")

# Fetcher contract: url -> {title, markdown, source_type, metadata?}
# (routers.ingest_router.fetch_web). Injected so tests never hit the network.
Fetcher = Callable[[str], Awaitable[dict]]


def extract_url(text: str) -> Optional[str]:
    """First http(s) URL inside shared text (Android share sheets often put
    the link in ``text`` and leave ``url`` empty)."""
    match = _URL_RE.search(text or "")
    if not match:
        return None
    return match.group(0).rstrip(").,;]")


def _clean_title(raw: Optional[str], fallback: str) -> str:
    title = " ".join((raw or "").split())[:MAX_CAPTURE_TITLE].strip()
    return title or fallback


def _host_title(url: str) -> str:
    host = urlparse(url).netloc or url
    return host[:MAX_CAPTURE_TITLE]


class CaptureService:
    def __init__(self, pad_writes: PadWriteService, fetcher: Optional[Fetcher] = None):
        self.pad_writes = pad_writes
        self._fetcher = fetcher

    async def _fetch(self, url: str) -> dict:
        if self._fetcher is not None:
            return await self._fetcher(url)
        # Local import: ingest_router pulls heavy optional deps (whisper,
        # pypdf) that the v1 router should not pay for at import time.
        from routers.ingest_router import fetch_web

        return await fetch_web(url)

    async def capture(
        self,
        principal: Principal,
        *,
        url: Optional[str] = None,
        text: Optional[str] = None,
        title: Optional[str] = None,
        tags: Optional[list[str]] = None,
        idempotency_key: Optional[str] = None,
    ) -> tuple[dict[str, Any], bool, bool]:
        """Create the captured pad. Returns (pad_summary, replayed, fetched)."""
        url = (url or "").strip() or None
        text = (text or "").strip() or None
        if url and not url.lower().startswith(("http://", "https://")):
            raise ValidationError("url must be an http(s) URL")
        if url and len(url) > 2048:
            raise ValidationError("url must be 2048 characters or fewer")
        if text and len(text) > MAX_CAPTURE_TEXT:
            raise ValidationError("text exceeds the capture size limit")
        if not url and not text:
            raise ValidationError("capture requires a url or text")

        # Share sheets: the link often arrives inside the text. Promote it
        # to source_url (provenance) but keep the text as the content.
        if not url and text:
            url = extract_url(text)

        fetched = False
        source_type = "capture"
        if text:
            content = text
            if url and url not in text:
                content = f"{text}\n\nSource : {url}"
            display_name = _clean_title(
                title,
                _clean_title(text.splitlines()[0] if text.splitlines() else "", "Capture"),
            )
        else:
            assert url is not None
            result = await self._fetch(url)
            fetched = True
            markdown = (result.get("markdown") or "").strip()
            source_type = (result.get("source_type") or "web")[:30]
            display_name = _clean_title(title or result.get("title"), _host_title(url))
            content = markdown or f"Source : {url}"
            if url not in content:
                content = f"{content}\n\nSource : {url}"

        clean_tags = ["capture"]
        for tag in tags or []:
            cleaned = tag.strip().lstrip("#")[:50]
            if cleaned and cleaned not in clean_tags:
                clean_tags.append(cleaned)

        pad, replayed = await self.pad_writes.create_pad(
            principal,
            display_name=display_name,
            pad_type="document",
            content=content,
            tags=clean_tags[:20],
            source_url=url,
            source_type=source_type,
            idempotency_key=idempotency_key,
        )
        return pad, replayed, fetched
