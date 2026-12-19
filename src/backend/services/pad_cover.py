"""Dashboard covers for pads whose first image is a dead relative ref.

Discovery (2026-12-19, aggregates only on the real library): the first
markdown image of 4,670 document pads is ``../media/<word><N>.jpg|png``
(``page0`` for 4,100 of them), never an https/http//api URL, so the
dashboard cover extraction accepted none of them. Those files were
never imported into Alcove (no file-storage for attachments: they live
inline as data URIs or not at all) and resolving the reference against
the pad's ``source_url`` origin 404s at every plausible path (sampled
HEAD probes). What does exist is the source itself: every one of those
pads carries an https ``source_url`` ending in ``.pdf`` that still
answers 200, and ``<N>`` is the 0-based page the extracted image came
from. The recoverable cover is therefore a render of page ``N`` of the
source PDF -- the same render the PDF ingest already stores as
``thumbnail_url`` for page 1, here derived lazily and cached in
``pad_covers`` instead of the pad row, so the pad list projection never
ships thousands of data URIs.

Safety shape:

* The client never sees ``source_url`` (it may be signed): previews
  return ``/api/pad/{id}/cover`` and the router serves the JPEG only
  after the exact readable boundary used by the pad list.
* The server fetch goes through ``services.public_http.get_public_url``
  (SSRF-hardened: scheme/port/credentials checked, every DNS answer
  globally routable, connection pinned to a validated IP, redirects
  re-validated, body capped while streaming). Only https PDF sources
  qualify; anything else honestly has no derived cover.
* Fetching a whole PDF is expensive (sampled source PDFs: median
  ~8 MB), so concurrency is capped, concurrent requests for the same
  pad are deduplicated, failures are negatively cached in-process, and
  a successful render is cached in the database keyed by a fingerprint
  of (source_url, image ref) so editing either invalidates it.
  ``scripts/backfill-pad-covers.py`` can pre-warm the cache at an
  operator-chosen rate; without it covers fill in as cards are viewed.
* The concurrency cap covers fetch *and* render together, and the
  render is bounded in width, height and pixels. Before the
  2026-12-19 prod OOM the semaphore wrapped only the fetch: renders
  ran unbounded in the threadpool (~40 at once), each still holding
  its whole PDF (up to the 80 Mio fetch cap), and the render scale
  was bounded in width only, so a tall page (poster, scan, infographic)
  could rasterise to an arbitrarily tall bitmap.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import os
import re
import time
from typing import Optional, Sequence
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from database.models.pad_cover_model import PadCoverStore
from error_logging import log_best_effort_failure

logger = logging.getLogger(__name__)

# ../media/page0.jpg, ./media/fig12.png, media/page3.jpeg -- a relative
# reference into a sibling "media" folder whose file name is a word
# followed by a page number, as PDF-to-markdown converters emit. Query
# strings, fragments, percent-encoding and backslashes never match, so
# a crafted ref cannot smuggle a different path past the parser.
_RELATIVE_PAGE_IMAGE = re.compile(
    r"^(?:\./|\.\./)*media/[A-Za-z]+(\d{1,6})\.(?:jpe?g|png)$",
    re.IGNORECASE,
)

# Whole-PDF fetch cap. Sampled source PDFs run to tens of MB; the cap
# is a memory bound (the body is held in RAM by public_http), paired
# with the concurrency cap below. Operators can lower it.
_MAX_PDF_BYTES = int(os.getenv("PAD_COVER_MAX_PDF_BYTES", str(80 * 1024 * 1024)))
_FETCH_TIMEOUT = float(os.getenv("PAD_COVER_FETCH_TIMEOUT", "60"))
_NEGATIVE_TTL = 3600.0

# One semaphore for the whole fetch+render pipeline: the PDF bytes
# are alive from the first fetched byte until the JPEG exists, so
# capping only the fetch still let unbounded renders each pin a
# whole PDF in RAM (2026-12-19 OOM contributor). Two concurrent
# pipelines bound the worst case to 2 x (_MAX_PDF_BYTES + one
# bounded bitmap + JPEG).
_cover_semaphore = asyncio.Semaphore(2)
# Public alias: the PDF ingest cover render shares this semaphore so
# dashboard covers and ingest covers together stay capped at two
# concurrent fetch/render pipelines pinning a whole PDF each.
cover_semaphore = _cover_semaphore
_pad_locks: dict[UUID, asyncio.Lock] = {}
_negative_cache: dict[tuple[UUID, str], float] = {}


def parse_relative_page_image(url: Optional[str]) -> Optional[int]:
    """Page index encoded in a relative ``media/<word><N>.<ext>`` ref."""
    if not url:
        return None
    match = _RELATIVE_PAGE_IMAGE.match(url.strip())
    if match is None:
        return None
    return int(match.group(1))


def _is_https_pdf_source(source_url: Optional[str]) -> bool:
    if not source_url:
        return False
    try:
        parsed = urlsplit(source_url)
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and bool(parsed.hostname)
        and not parsed.username
        and not parsed.password
        and parsed.path.lower().endswith(".pdf")
    )


def derived_cover_page(
    candidates: Sequence[Optional[str]], source_url: Optional[str]
) -> Optional[int]:
    """Page to render for a derived cover, or None if not derivable.

    ``candidates`` are the cover image refs in dashboard order
    (markdown first, then HTML). Only a relative page-image ref paired
    with an https PDF source qualifies; absolute refs keep the legacy
    behaviour in the router and never reach this function as a cover.
    """
    if not _is_https_pdf_source(source_url):
        return None
    for candidate in candidates:
        page = parse_relative_page_image(candidate)
        if page is not None:
            return page
    return None


def cover_fingerprint(source_url: str, candidates: Sequence[Optional[str]]) -> str:
    """Cache key binding a rendered cover to its exact inputs."""
    material = "\x00".join([source_url, *[c or "" for c in candidates]])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


# Render bounds: a dashboard card never needs more than this, and
# the height/pixel caps are what stop a tall page from rasterising
# to a multi-hundred-megapixel bitmap (width-only scaling did).
_MAX_COVER_WIDTH = 640
_MAX_COVER_HEIGHT = 1280
_MAX_COVER_PIXELS = _MAX_COVER_WIDTH * _MAX_COVER_HEIGHT


def _render_scale(
    page_width: float,
    page_height: float,
    max_width: int = _MAX_COVER_WIDTH,
    max_height: int = _MAX_COVER_HEIGHT,
    max_pixels: int = _MAX_COVER_PIXELS,
) -> float:
    """Scale fitting a page inside width, height *and* pixel bounds."""
    width = max(float(page_width), 1.0)
    height = max(float(page_height), 1.0)
    return min(
        max_width / width,
        max_height / height,
        (max_pixels / (width * height)) ** 0.5,
    )


def render_pdf_page_jpeg(
    data: bytes,
    page_index: int,
    max_width: int = _MAX_COVER_WIDTH,
    max_height: int = _MAX_COVER_HEIGHT,
) -> Optional[bytes]:
    """Render one PDF page to JPEG bytes, at most 640x1280 px.

    Page numbering is 0-based in the discovered corpus (``page0`` is
    the first page). A ref naming exactly ``len(pdf)`` is treated as
    1-based numbering of the last page; anything further is honestly
    unrenderable rather than silently showing the wrong page.
    """
    try:
        import pypdfium2 as pdfium
        from PIL import Image  # noqa: F401  (render().to_pil() needs PIL)

        pdf = pdfium.PdfDocument(data)
        if len(pdf) == 0:
            return None
        if page_index >= len(pdf):
            if page_index == len(pdf) and page_index > 0:
                page_index -= 1
            else:
                return None
        page = pdf[page_index]
        scale = _render_scale(
            page.get_width(), page.get_height(), max_width, max_height
        )
        pil_img = page.render(scale=scale).to_pil().convert("RGB")
        # pdfium rounds the raster size up; never ship (or keep) a
        # bitmap past the bounds even by a pixel.
        if pil_img.width > max_width or pil_img.height > max_height:
            pil_img.thumbnail((max_width, max_height))
        buf = io.BytesIO()
        pil_img.save(buf, format="JPEG", quality=78, optimize=True)
        return buf.getvalue()
    except Exception:
        log_best_effort_failure(logger, "pad_cover_render")
        return None


async def _fetch_source_pdf(source_url: str) -> Optional[bytes]:
    """Fetch the source PDF through the SSRF-hardened public fetcher."""
    from services.public_http import get_public_url

    try:
        resp = await get_public_url(
            source_url,
            timeout=_FETCH_TIMEOUT,
            headers={"User-Agent": "Alcove cover fetch"},
            max_bytes=_MAX_PDF_BYTES,
        )
    except Exception:
        log_best_effort_failure(logger, "pad_cover_fetch")
        return None
    if resp.status_code != 200:
        return None
    data = resp.content
    # Content-Type can lie; the magic bytes are what the renderer eats.
    if not data.startswith(b"%PDF"):
        return None
    return data


async def get_or_create_cover(
    session: AsyncSession,
    pad_id: UUID,
    source_url: Optional[str],
    candidates: Sequence[Optional[str]],
) -> Optional[bytes]:
    """Cached derived-cover JPEG for a pad, rendering on first view.

    Authorization is the caller's job (the router applies the readable
    boundary before calling); this function only derives and caches.
    Returns None when no cover is derivable or the source cannot be
    fetched/rendered -- the dashboard then keeps its excerpt card.
    """
    page = derived_cover_page(candidates, source_url)
    if page is None or source_url is None:
        return None
    fingerprint = cover_fingerprint(source_url, candidates)

    cached = await session.get(PadCoverStore, pad_id)
    if cached is not None and cached.source_hash == fingerprint:
        return cached.jpeg

    lock = _pad_locks.setdefault(pad_id, asyncio.Lock())
    async with lock:
        # Re-check under the lock: a concurrent request may have filled
        # the cache while this one waited.
        cached = await session.get(PadCoverStore, pad_id)
        if cached is not None and cached.source_hash == fingerprint:
            return cached.jpeg
        negative_until = _negative_cache.get((pad_id, fingerprint), 0.0)
        if negative_until > time.monotonic():
            return None
        # Fetch and render under the same semaphore, and drop the
        # PDF bytes before releasing it: total concurrent pipelines
        # (and therefore pinned PDFs/bitmaps) stay capped at 2.
        async with _cover_semaphore:
            data = await _fetch_source_pdf(source_url)
            jpeg = None
            if data is not None:
                try:
                    jpeg = await run_in_threadpool(
                        render_pdf_page_jpeg, data, page
                    )
                finally:
                    del data
        if jpeg is None:
            _negative_cache[(pad_id, fingerprint)] = (
                time.monotonic() + _NEGATIVE_TTL
            )
            return None
        if cached is None:
            session.add(
                PadCoverStore(
                    pad_id=pad_id, source_hash=fingerprint, jpeg=jpeg
                )
            )
        else:
            cached.source_hash = fingerprint
            cached.jpeg = jpeg
        await session.commit()
        return jpeg


async def cover_exists(session: AsyncSession, pad_id: UUID) -> bool:
    """Whether a cached cover row exists (backfill reporting)."""
    found = await session.execute(
        select(PadCoverStore.pad_id).where(PadCoverStore.pad_id == pad_id)
    )
    return found.scalar_one_or_none() is not None
