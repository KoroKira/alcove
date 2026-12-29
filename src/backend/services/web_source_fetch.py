"""Explicit-URL web fetch for #508 sourced chat.

Self-managed: no search API, no external key, no account. The user
supplies up to WEB_SOURCE_MAX_URLS URLs directly (pasted into the
chat's web-scope box); each is fetched server-side through the
existing SSRF-hardened fetcher (services/public_http.py, #109) --
loopback/private/link-local/reserved addresses are blocked after DNS,
every redirect hop is re-validated, the body is streamed under a byte
cap, and no cookie or Authorization header is ever sent or forwarded.
Only text/html and text/plain responses are accepted; everything else
(images, PDFs, JSON APIs...) is reported as unsupported rather than
guessed at. HTML is reduced to plain readable text with the same
stdlib extractor as the web clipper (routers/ai/clip.py), so a cited
excerpt is always a verbatim fragment of that text -- no script
execution, no markup interpretation beyond text extraction.

One bad URL never fails the whole batch: ``fetch_web_source`` catches
every failure (SSRF block, timeout, wrong content type, non-2xx) into
a ``status: "error"`` entry instead of raising, so the caller still
gets citations from the URLs that did resolve.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from typing_extensions import TypedDict

from services.public_http import get_public_url

logger = logging.getLogger(__name__)

WEB_SOURCE_MAX_URLS = 5
WEB_SOURCE_TIMEOUT = 10.0
# Smaller than public_http's own 16 MiB default: a chat source is read
# once for a handful of passages, never streamed to disk, so the cap
# can stay tight regardless of the operator's PUBLIC_HTTP_MAX_BYTES.
WEB_SOURCE_MAX_BYTES = int(os.getenv("WEB_CHAT_MAX_SOURCE_BYTES", str(3_000_000)))
WEB_SOURCE_MAX_TEXT_CHARS = 200_000
_ALLOWED_CONTENT_TYPES = ("text/html", "text/plain")


class WebSource(TypedDict):
    url: str
    final_url: str
    title: str
    text: str
    content_type: str
    status: str  # "ok" | "error"
    detail: Optional[str]
    accessed_at: str


def _accessed_at() -> str:
    return datetime.now(timezone.utc).isoformat()


def _error(url: str, accessed_at: str, detail: str, *, final_url: Optional[str] = None,
           content_type: str = "") -> WebSource:
    return {
        "url": url, "final_url": final_url or url, "title": "", "text": "",
        "content_type": content_type, "status": "error", "detail": detail,
        "accessed_at": accessed_at,
    }


async def fetch_web_source(url: str) -> WebSource:
    """Fetch one explicit URL; never raises for a single-source failure."""
    accessed_at = _accessed_at()
    try:
        resp = await get_public_url(
            url, timeout=WEB_SOURCE_TIMEOUT, max_bytes=WEB_SOURCE_MAX_BYTES,
            headers={"User-Agent": "Mozilla/5.0 (alcove web-sourced chat)"},
        )
    except HTTPException as exc:
        # Covers the SSRF-hardened fetcher's own rejections (private/
        # loopback/reserved address, disallowed port, redirect loop,
        # oversized body, timeout) -- exc.detail is already a safe,
        # user-facing French string, never raw exception internals.
        return _error(url, accessed_at, str(exc.detail))
    except Exception:
        logger.warning("web source fetch failed url=%s", url, exc_info=True)
        return _error(url, accessed_at, "Récupération de la page impossible")

    final_url = str(resp.url)
    content_type = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    if not (200 <= resp.status_code < 300):
        return _error(url, accessed_at, f"Réponse HTTP {resp.status_code}",
                      final_url=final_url, content_type=content_type)
    if content_type not in _ALLOWED_CONTENT_TYPES:
        return _error(
            url, accessed_at,
            "Type de contenu non pris en charge (HTML ou texte brut uniquement)",
            final_url=final_url, content_type=content_type,
        )

    if content_type == "text/html":
        from routers.ai.clip import _MarkdownExtractor
        title, text = _MarkdownExtractor().extract(resp.text[:1_500_000])
    else:
        title, text = "", resp.text

    text = text[:WEB_SOURCE_MAX_TEXT_CHARS]
    title = (title or final_url)[:300]
    return {
        "url": url, "final_url": final_url, "title": title, "text": text,
        "content_type": content_type, "status": "ok", "detail": None,
        "accessed_at": accessed_at,
    }


async def fetch_web_sources(urls: list[str]) -> list[WebSource]:
    """Fetch every URL concurrently, deduplicated and bounded in count."""
    deduped: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        u = (raw or "").strip()
        if not u or u in seen:
            continue
        seen.add(u)
        deduped.append(u)
    if len(deduped) > WEB_SOURCE_MAX_URLS:
        raise HTTPException(400, f"{WEB_SOURCE_MAX_URLS} URLs maximum")
    if not deduped:
        return []
    return list(await asyncio.gather(*(fetch_web_source(u) for u in deduped)))
