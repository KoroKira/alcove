"""Pad provenance helpers (issue #121).

Trust in a capture-heavy workspace comes from verifiability: where a
pad came from, when, and how it was transformed. These helpers keep
that honest — canonical URLs for ingest dedupe, source-type inference
only where unambiguous, never a fabricated reliability score.
"""

from __future__ import annotations

from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

SOURCE_TYPES = (
    "web", "youtube", "pdf", "reddit", "file", "media",
    "obsidian", "notion", "recall", "bookmarks", "manual", "agent",
)

# Tracking parameters that never change the underlying source.
_TRACKING_PARAMS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "si", "feature", "ref", "ref_src",
})


def canonical_url(url: str) -> str:
    """Normal form for dedupe: same source, different share link → same key."""
    parsed = urlparse(url.strip())
    if not parsed.netloc:
        return url.strip().rstrip("/")
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    # youtu.be/<id> and youtube.com/watch?v=<id> are the same source.
    if host == "youtu.be" and parsed.path.strip("/"):
        return f"https://youtube.com/watch?v={parsed.path.strip('/')}"
    query = [
        (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_PARAMS
    ]
    path = parsed.path.rstrip("/") or "/"
    return urlunparse((
        (parsed.scheme or "https").lower(), host, path, "",
        urlencode(sorted(query)), "",
    ))


def infer_source_type(source_url: Optional[str]) -> Optional[str]:
    """Backfill guess from the URL alone; None when ambiguous."""
    if not source_url:
        return None
    parsed = urlparse(source_url)
    host = (parsed.netloc or "").lower()
    if host.endswith(("youtube.com", "youtu.be")):
        return "youtube"
    if host.endswith("reddit.com"):
        return "reddit"
    if parsed.path.lower().endswith(".pdf"):
        return "pdf"
    if host:
        return "web"
    return None
