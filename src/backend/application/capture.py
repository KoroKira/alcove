"""Zero-friction capture: turn a URL and/or a text snippet into a pad.

One entry point shared by every capture surface (browser extension,
bookmarklet page, PWA share target, scripts): the caller sends whatever it
has — a page URL, a selection, a shared text — and gets a private document
pad back. Except for share-target links, when only a URL is given, the page is fetched and extracted with
the same public-URL pipeline as ``POST /api/ingest/web`` (SSRF-guarded);
when text is given it is kept verbatim and no fetch happens, so capturing
a selection never re-downloads the page.

Auth is NOT handled here: the HTTP boundary requires the narrow
``capture:write`` scope (or a browser session). This service only builds
the pad (or appends a clip section to a chosen destination document pad)
through :class:`PadWriteService`, so audit, idempotency, tags and
provenance (``source_url`` / ``source_type`` / ``ingested_at``) behave
exactly like every other pad creation.
"""

from __future__ import annotations

import base64
import binascii
import re
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import urlparse
from uuid import UUID

from pydantic import HttpUrl

from application.errors import ValidationError
from application.pad_writes import PadWriteService
from application.principal import Principal

MAX_CAPTURE_TEXT = 200_000
MAX_CAPTURE_TITLE = 100
# A visible-tab screenshot travels as a base64 data URL inside the JSON
# body and lands as a Markdown image in the pad (no separate blob store,
# no migration). The cap keeps the whole pad under the 2 MB pad-data
# limit; the extension downscales/re-encodes to JPEG before sending.
MAX_SCREENSHOT_CHARS = 1_500_000
MAX_SCREENSHOT_BYTES = 1_100_000
CAPTURE_KINDS = {"selection", "page", "screenshot", "note"}

_SCREENSHOT_RE = re.compile(
    r"^data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/]+={0,2})$"
)
_SCREENSHOT_MAGIC = {
    "png": lambda raw: raw.startswith(b"\x89PNG\r\n\x1a\n"),
    "jpeg": lambda raw: raw.startswith(b"\xff\xd8\xff"),
    "webp": lambda raw: len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP",
}


def validate_screenshot(data_url: str) -> str:
    """Return the screenshot data URL unchanged, or raise ValidationError.

    Only raster formats a browser screenshot can produce, base64 that
    actually decodes, magic bytes matching the declared type (a renamed
    SVG/HTML payload must never land in a pad as an ``<img>``), and a
    hard size cap.
    """
    value = (data_url or "").strip()
    if len(value) > MAX_SCREENSHOT_CHARS:
        raise ValidationError("screenshot exceeds the capture size limit")
    match = _SCREENSHOT_RE.match(value)
    if not match:
        raise ValidationError("screenshot must be a png/jpeg/webp base64 data URL")
    kind, encoded = match.groups()
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValidationError("screenshot is not valid base64") from error
    if not raw or len(raw) > MAX_SCREENSHOT_BYTES:
        raise ValidationError("screenshot exceeds the capture size limit")
    if not _SCREENSHOT_MAGIC[kind](raw):
        raise ValidationError("screenshot bytes do not match the declared image type")
    return value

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
        destination_pad_id: Optional[UUID] = None,
        screenshot: Optional[str] = None,
        kind: Optional[str] = None,
        source: Optional[str] = None,
        folder: Optional[str] = None,
    ) -> tuple[dict[str, Any], bool, bool]:
        """Create the captured pad, or append the clip to an existing
        document pad when ``destination_pad_id`` is set (web clipper
        destination picker). Returns (pad_summary, replayed, fetched)."""
        shared = source == "share-target"
        if shared:
            if destination_pad_id or screenshot is not None or kind:
                raise ValidationError("share target only creates new text or link pads")
            if len(title or "") > MAX_CAPTURE_TITLE or len(text or "") > 4000 or len(tags or []) > 19:
                raise ValidationError("shared content exceeds the capture limits")
        url = (url or "").strip() or None
        text = (text or "").strip() or None
        screenshot = validate_screenshot(screenshot) if screenshot else None
        if kind is not None and kind not in CAPTURE_KINDS:
            raise ValidationError("kind must be selection, page, screenshot or note")
        if url and not url.lower().startswith(("http://", "https://")):
            raise ValidationError("url must be an http(s) URL")
        if url and len(url) > 2048:
            raise ValidationError("url must be 2048 characters or fewer")
        if text and len(text) > MAX_CAPTURE_TEXT:
            raise ValidationError("text exceeds the capture size limit")
        if not url and not text and not screenshot:
            raise ValidationError("capture requires a url, text or screenshot")

        # Share sheets: the link often arrives inside the text. Promote it
        # to source_url (provenance) but keep the text as the content.
        if not url and text:
            url = extract_url(text)

        fetched = False
        source_type = "share-target" if shared else "capture"
        if shared:
            if text and re.match(r"^(?:javascript|data):", text, re.I):
                raise ValidationError("unsupported shared content")
            if url:
                try:
                    if not re.match(r"^https?://[^/\\\s]", url, re.I) or re.search(r"[\s\\]", url):
                        raise ValueError
                    parsed = HttpUrl(url)
                    if parsed.username or parsed.password or len(str(parsed)) > 2048:
                        raise ValueError
                    url = str(parsed)
                except ValueError as error:
                    raise ValidationError("invalid shared HTTP(S) URL") from error
                text = text or url
        if text or screenshot:
            # Client-side content (selection, cleaned page text, visible-tab
            # screenshot): kept as sent, the page is never re-fetched.
            parts = []
            if text:
                parts.append(text)
            if screenshot:
                alt = _clean_title(title, "Capture d'écran").replace("[", "").replace("]", "")
                parts.append(f"![{alt}]({screenshot})")
            content = "\n\n".join(parts)
            if url and url not in content:
                content = f"{content}\n\nSource : {url}"
            fallback = (
                _clean_title(text.splitlines()[0] if text and text.splitlines() else "", "")
                or (f"Capture d'écran — {_host_title(url)}" if screenshot and url else "")
                or "Capture"
            )
            display_name = _clean_title(title, fallback)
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
        if kind:
            clean_tags.append(f"clip-{kind}")
        for tag in tags or []:
            cleaned = tag.strip().lstrip("#")[:50]
            if cleaned and cleaned not in clean_tags:
                clean_tags.append(cleaned)

        if destination_pad_id is not None:
            # Append-only: the clip becomes a new section at the end of the
            # destination document pad. The capture scope never replaces,
            # edits or deletes existing content.
            section = f"## {display_name}\n\n{content}"
            pad, replayed = await self.pad_writes.append_capture(
                principal,
                destination_pad_id,
                markdown=section,
                idempotency_key=idempotency_key,
            )
            return pad, replayed, fetched

        pad, replayed = await self.pad_writes.create_pad(
            principal,
            display_name=display_name,
            pad_type="document",
            content=content,
            tags=clean_tags[:20],
            folder=folder,
            source_url=url,
            source_type=source_type,
            idempotency_key=idempotency_key,
            # #501: a new captured pad always starts in the inbox; an
            # appended clip (destination_pad_id branch above) never
            # reaches this line, so it never gets an inbox entry.
            inbox=True,
        )
        return pad, replayed, fetched
