"""Content ingestion — turn an external source (web page, PDF, YouTube video)
into Markdown + metadata that the frontend can drop into a pad.

Design: these endpoints ONLY fetch and extract. Pad creation and the "what do
you want to do with it" AI actions (summarize / tags / flashcards / RAG) are
driven from the frontend, reusing the existing /api/ai/* endpoints.

Privacy: the only outbound traffic is this server fetching the *public* source
the user asked for. Nothing of the user's data leaves the machine; all AI
processing stays on Ollama (and, for Phase 2, a local Whisper model).
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import uuid
import zipfile
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from html import unescape as _html_unescape
from urllib.parse import unquote, urlsplit
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel

from dependencies import UserSession, require_auth
from error_logging import log_best_effort_failure
from routers.ai.clip import _MarkdownExtractor  # reuse the stdlib readability
from config import SYNC_DIR
from services.ai_admission import charge_user, inference_slot
from services.public_http import get_public_url, get_public_url_to_file
from services.upload_cap import DEFAULT_MEDIA_MAX_MB

logger = logging.getLogger(__name__)

ingest_router = APIRouter(prefix="/api/ingest")

_UA = "Mozilla/5.0 (alcove ingest)"
_MAX_CHARS = 200_000


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def _env_float(name: str, default: float, minimum: float = 0.1) -> float:
    try:
        return max(minimum, float(os.getenv(name, str(default))))
    except ValueError:
        return default


# ── Ingest bounds (lot E) ───────────────────────────────────────────────────
# Every expensive ingest path is bounded in size, time and concurrency,
# with the same numbers wherever the same resource is consumed:
#   * document extraction (pypdf / markitdown): 2 at a time, page/char/
#     zip-expansion caps inside the extractors, hard timeout outside;
#   * downloads (audio URL, yt-dlp): 2 at a time, streamed to disk
#     under a disk reservation taken *before* the first byte;
#   * transcription: one Whisper at a time (existing lock), sources
#     capped at 2 h, hard timeout, transcript capped;
#   * media uploads: 2 GiB default everywhere (the value prod already
#     ran), concurrent spool capped in services/upload_cap.py.
_MAX_UPLOAD_BYTES = _env_int("MAX_UPLOAD_BYTES", 25 * 1024 * 1024)
_PDF_MAX_PAGES = _env_int("INGEST_PDF_MAX_PAGES", 500)
_EXTRACT_TIMEOUT = _env_float("INGEST_EXTRACT_TIMEOUT", 90)
_COVER_RENDER_TIMEOUT = _env_float("INGEST_COVER_TIMEOUT", 30)
_ZIP_MAX_ENTRIES = _env_int("INGEST_ZIP_MAX_ENTRIES", 2000)
_ZIP_MAX_UNCOMPRESSED_BYTES = _env_int("INGEST_ZIP_MAX_UNCOMPRESSED_MB", 128) * 1024 * 1024
_ZIP_MAX_RATIO = _env_int("INGEST_ZIP_MAX_RATIO", 100)
_PDF_PERSIST_QUOTA_BYTES = _env_int("PDF_PERSIST_QUOTA_MB", 512) * 1024 * 1024
_PDF_PERSIST_MAX_FILES = _env_int("PDF_PERSIST_MAX_FILES", 1000)
_DISK_RESERVE_BYTES = _env_int("INGEST_DISK_RESERVE_MB", 512) * 1024 * 1024
_MAX_MEDIA_BYTES = _env_int("MEDIA_MAX_MB", DEFAULT_MEDIA_MAX_MB) * 1024 * 1024
_AUDIO_URL_MAX_BYTES = _env_int("AUDIO_URL_MAX_MB", 200) * 1024 * 1024
_MAX_TRANSCRIBE_SECONDS = _env_int("WHISPER_MAX_DURATION_SECONDS", 2 * 3600)
_WHISPER_TIMEOUT = _env_float("WHISPER_TIMEOUT_SECONDS", 1800)
_MAX_TRANSCRIPT_CHARS = 400_000
_YT_MAX_DURATION_SECONDS = _env_int("YTDLP_MAX_DURATION_SECONDS", 2 * 3600)
_YT_MAX_FILESIZE_BYTES = _env_int("YTDLP_MAX_FILESIZE_MB", 200) * 1024 * 1024
_YTDLP_SOCKET_TIMEOUT = _env_float("YTDLP_SOCKET_TIMEOUT", 30)
_YT_INFO_TIMEOUT = _env_float("YTDLP_INFO_TIMEOUT", 60)
_YT_DOWNLOAD_TIMEOUT = _env_float("YTDLP_DOWNLOAD_TIMEOUT", 600)

# Two document extractions at once: each can pin a 25 MiB upload plus
# its extracted text, and pypdf/markitdown are CPU-bound anyway.
_extract_semaphore = asyncio.Semaphore(2)
# Two outbound downloads at once (audio URL + yt-dlp share the pool):
# each reserves its worst-case size on disk before fetching.
_download_semaphore = asyncio.Semaphore(2)
# Metadata extraction gets its own pool: a caption lookup should not
# queue behind two 10-minute episode downloads.
_yt_info_semaphore = asyncio.Semaphore(2)
_DOWNLOAD_QUEUE_TIMEOUT = _env_float("INGEST_DOWNLOAD_QUEUE_TIMEOUT", 120)


async def _run_bounded(
    func, *args, semaphore, timeout: float, detail: str,
    queue_timeout: Optional[float] = None,
):
    """Run a blocking function in the threadpool under a concurrency
    semaphore (or lock), with separate queue and execution deadlines
    (queue defaults to the execution timeout).

    On timeout the caller gets a 504 immediately, but the slot is only
    released when the thread actually finishes: releasing it early
    would let a zombie extraction/download/transcription run alongside
    its replacement and silently double the bound.
    """
    try:
        await asyncio.wait_for(
            semaphore.acquire(),
            timeout if queue_timeout is None else queue_timeout,
        )
    except (asyncio.TimeoutError, TimeoutError):
        raise HTTPException(504, detail)
    task = asyncio.ensure_future(run_in_threadpool(func, *args))
    try:
        result = await asyncio.wait_for(asyncio.shield(task), timeout)
    except (asyncio.TimeoutError, TimeoutError):
        task.add_done_callback(lambda _t: semaphore.release())
        raise HTTPException(504, detail)
    except BaseException:
        if task.done():
            semaphore.release()
        else:
            task.add_done_callback(lambda _t: semaphore.release())
        raise
    semaphore.release()
    return result


@contextlib.asynccontextmanager
async def _semaphore_slot(semaphore, timeout: float, detail: str):
    """Acquire a semaphore with a queue deadline (async work variant
    of _run_bounded, for fetches that are already async)."""
    try:
        await asyncio.wait_for(semaphore.acquire(), timeout)
    except (asyncio.TimeoutError, TimeoutError):
        raise HTTPException(429, detail)
    try:
        yield
    finally:
        semaphore.release()


# Disk reservations: bytes promised to in-flight downloads/copies that
# disk_usage cannot see yet. Checked and incremented synchronously
# (under a lock, since yt-dlp downloads reserve from a worker thread),
# so two concurrent fetches cannot both pass against the same free
# space. The reservation covers the fetch/copy itself; once the file
# exists, disk_usage accounts for it directly.
_disk_lock = threading.Lock()
_reserved_disk_bytes = 0


@contextlib.contextmanager
def _disk_reservation(needed_bytes: int, directory: Optional[str] = None):
    """Reserve worst-case disk space before fetching/copying, or 507.

    Requires free space for the whole worst case plus an operator
    reserve, so an ingest can never be the thing that fills the disk
    the database lives on.
    """
    global _reserved_disk_bytes
    needed = max(0, int(needed_bytes))
    with _disk_lock:
        free = shutil.disk_usage(directory or tempfile.gettempdir()).free
        if free - _reserved_disk_bytes < needed + _DISK_RESERVE_BYTES:
            raise HTTPException(
                507,
                "Espace disque insuffisant pour cet import, réessaie plus tard",
            )
        _reserved_disk_bytes += needed
    try:
        yield
    finally:
        with _disk_lock:
            _reserved_disk_bytes = max(0, _reserved_disk_bytes - needed)


async def _read_upload_capped(file: UploadFile, max_bytes: int) -> bytes:
    """Read an upload in chunks, aborting with 413 as soon as it crosses
    max_bytes — never buffer an unbounded file in memory first (issue #109).
    The ASGI guard in services/upload_cap.py additionally bounds how much
    Starlette spools to disk before this endpoint even runs."""
    size = getattr(file, "size", None)
    if size is not None and size > max_bytes:
        raise HTTPException(413, "Fichier trop volumineux")
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(1024 * 1024):
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(413, "Fichier trop volumineux")
        chunks.append(chunk)
    return b"".join(chunks)


_persist_lock = threading.Lock()


def _persist_pdf(data: bytes, owner_id) -> Optional[str]:
    """Keep uploaded PDFs so an ingested note can reopen its source later.

    Content-addressed (sha256 file name): re-ingesting the same PDF is
    a dedup hit, not a second copy. Per-user quota (bytes + file
    count, legacy uuid-named files included in the accounting): past
    it the PDF is simply not kept and the ingest still succeeds
    without a stored source, rather than failing the user's import or
    growing the disk without bound. Writes are atomic (temp + rename)
    so a crash never leaves a truncated file under a hash name.
    Blocking (directory scan + write): call me in a threadpool.
    """
    if not SYNC_DIR:
        return None
    token = f"{hashlib.sha256(data).hexdigest()}.pdf"
    folder = os.path.join(SYNC_DIR, "_files", str(owner_id))
    with _persist_lock:
        os.makedirs(folder, exist_ok=True)
        dest = os.path.join(folder, token)
        if os.path.isfile(dest) and os.path.getsize(dest) == len(data):
            return f"/api/ingest/pdf-file/{token}"
        total = 0
        count = 0
        for name in os.listdir(folder):
            if not name.endswith(".pdf"):
                continue
            try:
                total += os.path.getsize(os.path.join(folder, name))
            except OSError:
                continue
            count += 1
        if (
            count >= _PDF_PERSIST_MAX_FILES
            or total + len(data) > _PDF_PERSIST_QUOTA_BYTES
        ):
            logger.warning(
                "persisted-PDF quota reached (%d files, %d bytes); "
                "source PDF not kept", count, total,
            )
            return None
        tmp_path = os.path.join(folder, f".{token}.{uuid.uuid4()}.tmp")
        try:
            with open(tmp_path, "wb") as handle:
                handle.write(data)
            os.replace(tmp_path, dest)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
    return f"/api/ingest/pdf-file/{token}"


@ingest_router.get("/pdf-file/{token}")
async def read_pdf_file(token: str, user: UserSession = Depends(require_auth)):
    # sha256 names (current) and uuid names (pre-dedup files) only.
    if not re.fullmatch(r"(?:[0-9a-f]{64}|[0-9a-f-]{36})\.pdf", token) or not SYNC_DIR:
        raise HTTPException(404, "PDF introuvable")
    path = os.path.join(SYNC_DIR, "_files", str(user.id), token)
    if not os.path.isfile(path):
        raise HTTPException(404, "PDF introuvable")
    return FileResponse(path, media_type="application/pdf", filename=token)


class IngestUrlRequest(BaseModel):
    url: str


# ── Web ─────────────────────────────────────────────────────────────────────

# Meta tags that carry the "hero image" of a page — checked in priority
# order. og:image is the standard ; twitter:image is the fallback for
# sites that only ship a Twitter card ; og:image:secure_url wins over
# og:image when a page ships both (spec says the https variant is
# preferred). Regex covers both attribute orderings (property/name first
# vs content first) since HTML lets you write them either way.
_OG_IMAGE_META_NAMES = ("og:image:secure_url", "og:image", "og:image:url", "twitter:image", "twitter:image:src")


def _extract_og_image(html: str, base_url: str) -> Optional[str]:
    """Pull the first hero image URL from a page's <meta> tags. Returns
    an absolute URL (protocol-relative and root-relative sources get
    resolved against base_url). None if nothing matches."""
    # Attributes can appear in any order — try both.
    patterns = []
    for name in _OG_IMAGE_META_NAMES:
        esc = re.escape(name)
        patterns.append(re.compile(
            rf'<meta[^>]+(?:property|name)=["\']{esc}["\'][^>]+content=["\']([^"\']+)["\']',
            re.IGNORECASE,
        ))
        patterns.append(re.compile(
            rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']{esc}["\']',
            re.IGNORECASE,
        ))
    for pat in patterns:
        m = pat.search(html)
        if m:
            src = m.group(1).strip()
            if not src:
                continue
            if src.startswith("//"):
                return "https:" + src
            if src.startswith("/"):
                from urllib.parse import urlparse
                p = urlparse(base_url)
                return f"{p.scheme}://{p.netloc}{src}"
            if src.startswith(("http://", "https://")):
                return src
    return None


def _reddit_comments_to_markdown(children: list[dict], depth: int = 0, max_comments: int = 15) -> list[str]:
    """Flatten Reddit's nested comment tree into a depth-indented list,
    capped at max_comments top-level-equivalent entries so a huge thread
    doesn't blow past _MAX_CHARS. "more" stub nodes (Reddit's "load more
    comments" placeholders) are skipped — they carry no text."""
    lines: list[str] = []
    count = 0
    for child in children:
        if count >= max_comments:
            break
        if child.get("kind") != "t1":
            continue
        data = child.get("data", {})
        body = (data.get("body") or "").strip()
        author = data.get("author", "[deleted]")
        if body and body != "[deleted]" and body != "[removed]":
            indent = "  " * depth
            lines.append(f"{indent}- **{author}** : {body[:600]}")
            count += 1
        replies = data.get("replies")
        if isinstance(replies, dict):
            nested = replies.get("data", {}).get("children", [])
            lines.extend(_reddit_comments_to_markdown(nested, depth + 1, max_comments - count))
    return lines


async def _fetch_reddit(url: str) -> dict:
    """Reddit posts expose their full thread as public JSON at
    `{permalink}.json` — no auth, no API key, just the same URL a browser
    would load with `.json` appended. Returns {title, markdown, metadata,
    source_type} matching fetch_web's shape so callers don't need to know
    the source was Reddit rather than a generic page."""
    json_url = url.split("?")[0].rstrip("/") + ".json"
    try:
        resp = await get_public_url(
            json_url, headers={"User-Agent": _UA}, params={"raw_json": 1},
        )
        resp.raise_for_status()
        data = resp.json()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"Impossible de récupérer le post Reddit : {e}")

    if not isinstance(data, list) or len(data) < 1:
        raise HTTPException(502, "Réponse Reddit inattendue.")

    post = data[0]["data"]["children"][0]["data"]
    title = post.get("title", "Post Reddit")
    subreddit = post.get("subreddit_name_prefixed", post.get("subreddit", ""))
    author = post.get("author", "[deleted]")
    score = post.get("score", 0)
    selftext = (post.get("selftext") or "").strip()
    external_url = post.get("url_overridden_by_dest") or post.get("url", "")
    permalink = f"https://www.reddit.com{post.get('permalink', '')}"

    parts = [f"**{subreddit}** · posté par u/{author} · {score} points", ""]
    if selftext:
        parts.append(selftext)
    elif external_url and external_url != permalink:
        parts.append(f"Lien externe : {external_url}")
    parts.append("")

    comments = data[1]["data"]["children"] if len(data) > 1 else []
    comment_lines = _reddit_comments_to_markdown(comments)
    if comment_lines:
        parts.append("## Commentaires")
        parts.append("")
        parts.extend(comment_lines)

    markdown = "\n".join(parts)
    if len(markdown) > _MAX_CHARS:
        markdown = markdown[:_MAX_CHARS] + "\n\n*[contenu tronqué]*"

    thumb = post.get("thumbnail")
    meta: dict[str, Any] = {"source_url": permalink}
    if thumb and thumb.startswith("http"):
        meta["thumbnail"] = thumb

    return {"title": title, "markdown": markdown, "metadata": meta, "source_type": "reddit"}


async def fetch_web(url: str) -> dict:
    """Fetch a web page (or raw text/markdown file) → {title, markdown}."""
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(400, "URL invalide (http/https uniquement)")
    # Reddit posts: pull the public JSON thread (post + top comments) instead
    # of scraping the client-rendered HTML, which readability can't parse.
    if re.match(r"https?://(www\.|old\.)?reddit\.com/r/[^/]+/comments/", url):
        return await _fetch_reddit(url)
    # GitHub blob pages: fetch the raw file instead of the HTML viewer.
    gh = re.match(r"https://github\.com/([^/]+/[^/]+)/blob/(.+)", url)
    if gh:
        url = f"https://raw.githubusercontent.com/{gh.group(1)}/{gh.group(2)}"
    try:
        resp = await get_public_url(url, headers={"User-Agent": _UA})
        resp.raise_for_status()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"Impossible de récupérer la page : {e}")

    ctype = resp.headers.get("content-type", "")
    if "html" not in ctype:
        return {
            "title": url.rsplit("/", 1)[-1] or url,
            "markdown": resp.text[:_MAX_CHARS],
            "metadata": {"source_url": url},
            "source_type": "web",
        }
    html = resp.text[:1_500_000]
    title, markdown = _MarkdownExtractor().extract(html)
    if len(markdown) > _MAX_CHARS:
        markdown = markdown[:_MAX_CHARS] + "\n\n*[contenu tronqué]*"
    meta: dict[str, Any] = {"source_url": url}
    og = _extract_og_image(html, url)
    if og:
        meta["thumbnail"] = og
    return {
        "title": title or url,
        "markdown": markdown,
        "metadata": meta,
        "source_type": "web",
    }


@ingest_router.post("/web")
async def ingest_web(body: IngestUrlRequest, _: UserSession = Depends(require_auth)):
    return await fetch_web(body.url)


# ── Ingest suggestions (lot B) ──────────────────────────────────────────────
# After a capture/ingest the UI asks what Alcove *would* propose: a folder
# when a nearby cluster exists (#127 centroids), tags from the user's own
# vocabulary. Suggestions only — this endpoint persists nothing and the
# frontend applies a tag/folder only when the user explicitly accepts it.

class IngestSuggestionsRequest(BaseModel):
    title: str = ""
    markdown: str = ""
    # Capture flow: the pad already exists, exclude it from its own
    # neighbours (it would otherwise always be its closest match).
    exclude_pad_id: Optional[str] = None


@ingest_router.post("/suggestions")
async def ingest_suggestions(
    body: IngestSuggestionsRequest,
    user: UserSession = Depends(require_auth),
):
    import httpx

    from database.database import async_session
    from services.ingest_suggestions import build_suggestions
    from services.pad_centroids import centroids_for_pads, load_owner_pads
    from services.similarity import heavy_similarity_slot

    title = body.title[:200]
    content = body.markdown[:20000]
    # Lot C: metadata projection (never the ``data`` blob of up to
    # 2,000 pads) + SQL centroids with streamed JSONB fallback,
    # under the process-wide heavy-similarity semaphore. Same scan
    # boundary/cap/order as the legacy full-row load.
    async with heavy_similarity_slot():
        async with async_session() as session:
            scanned, _fingerprint = await load_owner_pads(session, user.id)
            pads = [
                pad for pad in scanned
                if pad.id != (body.exclude_pad_id or "")
            ]
            centroids = await centroids_for_pads(
                session, [uuid.UUID(pad.id) for pad in scanned]
            )

        # Best-effort semantic query vector; without Ollama the lexical
        # fallback in build_suggestions still answers, labelled as such.
        # Not charged to the AI quota: one small embedding per ingest, and a
        # 429 here would only punish the preview the user is looking at.
        query_vector = None
        if centroids:
            from services.pad_indexing import embed

            async with httpx.AsyncClient(timeout=4) as client:
                query_vector = await embed(f"{title}\n{content[:2000]}", client)

        return await run_in_threadpool(
            build_suggestions, pads, centroids, title, content, query_vector,
        )

# ── PDF ─────────────────────────────────────────────────────────────────────

def extract_pdf(
    data: bytes,
    max_pages: Optional[int] = None,
    max_chars: Optional[int] = None,
) -> tuple[str, str]:
    """(title, text) from a PDF byte string. Empty text ⇒ likely scanned.

    Bounded: at most ``max_pages`` pages are read and at most
    ``max_chars`` characters accumulated (a truncation marker says so
    when either cap cuts the document), instead of extracting a
    10,000-page PDF in full only for the caller to slice 200k chars.
    """
    from pypdf import PdfReader

    page_cap = _PDF_MAX_PAGES if max_pages is None else max_pages
    char_cap = _MAX_CHARS if max_chars is None else max_chars
    reader = PdfReader(io.BytesIO(data))
    meta_title = ""
    try:
        meta_title = (reader.metadata.title or "") if reader.metadata else ""
    except Exception:
        meta_title = ""
    parts: list[str] = []
    total_chars = 0
    truncated = False
    for index, page in enumerate(reader.pages):
        if index >= page_cap:
            truncated = True
            break
        try:
            t = (page.extract_text() or "").strip()
        except Exception:
            t = ""
        if not t:
            continue
        remaining = char_cap - total_chars
        if remaining <= 0:
            truncated = True
            break
        if len(t) > remaining:
            t = t[:remaining]
            truncated = True
        parts.append(t)
        total_chars += len(t) + 2
        if truncated:
            break
    text = "\n\n".join(parts)
    if truncated and text:
        text += "\n\n*[contenu tronqué]*"
    return meta_title[:500], text


def render_pdf_cover(data: bytes, max_width: int = 640) -> Optional[str]:
    """Render page 1 of a PDF to a base64 JPEG data URI, ~640px wide.

    Powers the Dashboard card thumbnail — an actual cover page carries so
    much more identity signal than a generic PDF icon that the extra tens
    of KB in the DB row pays for itself immediately. Silent None on any
    failure : the frontend already handles a missing thumbnail cleanly.

    The render itself is services.pad_cover.render_pdf_page_jpeg,
    bounded in width, height *and* pixels: the previous inline render
    scaled on width only, so a tall first page (poster, scan) could
    rasterise to an arbitrarily tall bitmap — the same hole the
    dashboard covers closed after the 2026-12-19 OOM.
    """
    try:
        import base64

        from services.pad_cover import render_pdf_page_jpeg

        jpeg = render_pdf_page_jpeg(data, 0, max_width=max_width)
        if not jpeg:
            return None
        b64 = base64.b64encode(jpeg).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"
    except Exception:
        log_best_effort_failure(logger, "pdf_thumbnail")
        return None


async def _render_cover_bounded(data: bytes) -> Optional[str]:
    """Ingest cover render under the shared cover semaphore (dashboard
    + ingest renders together capped at two) and a timeout. Best
    effort: a slow/failed cover never fails the ingest."""
    from services.pad_cover import cover_semaphore

    try:
        return await _run_bounded(
            render_pdf_cover, data,
            semaphore=cover_semaphore,
            timeout=_COVER_RENDER_TIMEOUT,
            queue_timeout=10,
            detail="Rendu de couverture trop long",
        )
    except HTTPException:
        log_best_effort_failure(logger, "pdf_thumbnail_timeout")
        return None


async def _extract_pdf_bounded(data: bytes) -> tuple[str, str]:
    """extract_pdf under the extraction semaphore + timeout; an
    unreadable PDF is a 422, not a 500."""
    try:
        return await _run_bounded(
            extract_pdf, data,
            semaphore=_extract_semaphore,
            timeout=_EXTRACT_TIMEOUT,
            queue_timeout=60,
            detail="Extraction du PDF trop longue, réessaie avec un fichier plus petit",
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(422, f"PDF illisible : {e}")


@ingest_router.post("/pdf")
async def ingest_pdf(
    file: Optional[UploadFile] = File(None),
    url: Optional[str] = Form(None),
    user: UserSession = Depends(require_auth),
):
    src_url = None
    filename = "document.pdf"
    uploaded = file is not None
    if file is not None:
        data = await _read_upload_capped(file, _MAX_UPLOAD_BYTES)
        filename = file.filename or filename
    elif url:
        src_url = url.strip()
        if not src_url.startswith(("http://", "https://")):
            raise HTTPException(400, "URL invalide (http/https uniquement)")
        try:
            # max_bytes: the body is capped while streaming, not after a
            # full download into memory (issue #109).
            resp = await get_public_url(
                src_url, timeout=30, headers={"User-Agent": _UA},
                max_bytes=_MAX_UPLOAD_BYTES,
            )
            resp.raise_for_status()
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(502, f"Impossible de récupérer le PDF : {e}")
        data = resp.content
        filename = src_url.rsplit("/", 1)[-1] or filename
    else:
        raise HTTPException(400, "Fournir un fichier PDF ou une URL")

    title, text = await _extract_pdf_bounded(data)
    if not text.strip():
        raise HTTPException(
            422,
            "Aucun texte extractible (PDF probablement scanné — l'OCR n'est pas géré ici).",
        )
    if uploaded:
        # Persist only a PDF that actually ingested (a failed extraction
        # used to leave an orphan copy eating the quota), off the event
        # loop: dedup/quota scan + write are blocking I/O.
        src_url = await run_in_threadpool(_persist_pdf, data, user.id)
    cover = await _render_cover_bounded(data)
    meta: dict[str, Any] = {"source_url": src_url, "filename": filename}
    if cover:
        meta["thumbnail"] = cover
    return {
        "title": title or filename,
        "markdown": text[:_MAX_CHARS],
        "metadata": meta,
        "source_type": "pdf",
    }


# ── YouTube ─────────────────────────────────────────────────────────────────

def parse_json3_captions(payload: dict) -> str:
    """YouTube json3 caption payload → plain transcript text."""
    lines = []
    for ev in payload.get("events", []):
        segs = ev.get("segs") or []
        text = "".join(s.get("utf8", "") for s in segs).strip()
        if text and text != "\n":
            lines.append(text)
    # Collapse the word-by-word cascades auto-captions produce.
    return "\n".join(lines)


def parse_vtt_captions(vtt: str) -> str:
    """Minimal WebVTT → plain transcript text (dedup consecutive lines)."""
    out, last = [], None
    for raw in vtt.splitlines():
        line = raw.strip()
        if (not line or line == "WEBVTT" or "-->" in line
                or line.isdigit() or line.startswith(("NOTE", "Kind:", "Language:"))):
            continue
        line = re.sub(r"<[^>]+>", "", line)  # strip <c>/<00:00:00.000> tags
        if line and line != last:
            out.append(line)
            last = line
    return "\n".join(out)


# ── Timestamped caption parsing ────────────────────────────────────────────
#
# Same content as the plain parsers above, but preserves per-caption timing so
# downstream code can feed the LLM a transcript the model can cite from, and
# so the UI can render clickable jump-to-timestamp buttons.

def parse_json3_segments(payload: dict) -> list[dict]:
    """YouTube json3 → [{start, end, text}] in seconds."""
    out = []
    for ev in payload.get("events", []):
        segs = ev.get("segs") or []
        text = "".join(s.get("utf8", "") for s in segs).strip()
        if not text or text == "\n":
            continue
        start_ms = ev.get("tStartMs")
        dur_ms = ev.get("dDurationMs") or 0
        if start_ms is None:
            continue
        start = start_ms / 1000.0
        out.append({"start": start, "end": start + dur_ms / 1000.0, "text": text})
    return out


_VTT_TS_RE = re.compile(
    r"(?P<start>\d{2}:\d{2}:\d{2}\.\d{3})\s*-->\s*(?P<end>\d{2}:\d{2}:\d{2}\.\d{3})"
)


def _vtt_time_to_seconds(ts: str) -> float:
    h, m, s = ts.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def parse_vtt_segments(vtt: str) -> list[dict]:
    """WebVTT → [{start, end, text}]. Dedups consecutive identical cues."""
    out: list[dict] = []
    lines = vtt.splitlines()
    i = 0
    last_text: Optional[str] = None
    while i < len(lines):
        line = lines[i].strip()
        m = _VTT_TS_RE.search(line)
        if not m:
            i += 1
            continue
        start = _vtt_time_to_seconds(m.group("start"))
        end = _vtt_time_to_seconds(m.group("end"))
        i += 1
        buf: list[str] = []
        while i < len(lines) and lines[i].strip() != "":
            cue = re.sub(r"<[^>]+>", "", lines[i]).strip()
            if cue:
                buf.append(cue)
            i += 1
        text = " ".join(buf).strip()
        if text and text != last_text:
            out.append({"start": start, "end": end, "text": text})
            last_text = text
    return out


def format_hms(seconds: float) -> str:
    """Format seconds as `MM:SS` (or `HH:MM:SS` past the hour)."""
    s = int(round(max(0.0, seconds)))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h:d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def segments_to_markdown(segments: list[dict], group_every_seconds: float = 30.0) -> str:
    """Render segments as `[MM:SS] text\\n[MM:SS] text` grouped every ~30s so
    the LLM sees a manageable number of anchor points and the reader gets a
    readable transcript (raw per-caption lines are too dense)."""
    if not segments:
        return ""
    out: list[str] = []
    bucket: list[str] = []
    bucket_start = segments[0]["start"]
    for seg in segments:
        if bucket and seg["start"] - bucket_start >= group_every_seconds:
            out.append(f"[{format_hms(bucket_start)}] " + " ".join(bucket))
            bucket = []
            bucket_start = seg["start"]
        bucket.append(seg["text"])
    if bucket:
        out.append(f"[{format_hms(bucket_start)}] " + " ".join(bucket))
    return "\n".join(out)


def _cap_segments(segments: list[dict], max_chars: int = _MAX_CHARS) -> list[dict]:
    """Bound a transcript segment list by cumulative text length.

    The markdown body was already sliced, but the raw segment list in
    metadata was not: a multi-hour caption track shipped unbounded.
    """
    out: list[dict] = []
    total = 0
    for seg in segments:
        total += len(seg.get("text") or "")
        if total > max_chars:
            break
        out.append(seg)
    return out


def _pick_caption_track(info: dict) -> Optional[list]:
    """Best available caption track (manual > auto; fr/en preferred)."""
    for source in ("subtitles", "automatic_captions"):
        tracks = info.get(source) or {}
        for lang in ("fr", "fr-FR", "en", "en-US", "en-GB"):
            if tracks.get(lang):
                return tracks[lang]
        for _lang, fmts in tracks.items():
            if fmts:
                return fmts
    return None


def _caption_fmt_url(fmts: list) -> tuple[Optional[str], Optional[str]]:
    """Pick a fetchable caption URL, preferring json3, then vtt. → (url, ext)."""
    for ext in ("json3", "vtt", "srv3"):
        for f in fmts:
            if f.get("ext") == ext and f.get("url"):
                return f["url"], ext
    if fmts and fmts[0].get("url"):
        return fmts[0]["url"], fmts[0].get("ext")
    return None, None


# Exact hosts yt-dlp may fetch for the YouTube endpoints. This must stay a
# host allowlist, never a substring check: "youtube.com" in url also matches
# http://keycloak:8080/youtube.com or a metadata-IP URL, and yt-dlp's generic
# extractor would happily fetch internal services (SSRF, issue #69 review).
_YOUTUBE_HOSTS = frozenset({
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
    "youtube-nocookie.com", "www.youtube-nocookie.com",
    "youtu.be", "www.youtu.be",
})


def _is_youtube_url(url: str) -> bool:
    parts = urlsplit((url or "").strip())
    return (
        parts.scheme in ("http", "https")
        and (parts.hostname or "").lower() in _YOUTUBE_HOSTS
    )


def _ytdlp_base_opts() -> dict:
    """Bounds every yt-dlp call shares: one video (never a playlist a
    watch URL happens to carry), a socket timeout so a stalled origin
    cannot hold the worker forever, and bounded retries."""
    return {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": _YTDLP_SOCKET_TIMEOUT,
        "retries": 2,
        "fragment_retries": 2,
    }


def _check_youtube_duration(info: dict) -> None:
    """Reject live streams and videos past the transcription cap
    *before* any audio byte is downloaded."""
    if info.get("is_live"):
        raise ValueError(
            "Les directs YouTube ne sont pas transcrits (durée non bornée)."
        )
    duration = info.get("duration")
    if duration and float(duration) > _YT_MAX_DURATION_SECONDS:
        raise ValueError(
            f"Vidéo trop longue ({int(float(duration) // 60)} min, "
            f"max {_YT_MAX_DURATION_SECONDS // 60} min pour la transcription)."
        )


def _extract_youtube_info(url: str) -> dict:
    """Blocking yt-dlp metadata extraction (run me in a threadpool)."""
    import yt_dlp

    opts = {
        **_ytdlp_base_opts(),
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": ["fr", "en"],
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False)


# Standard YouTube video-id shapes: watch?v=..., youtu.be/..., embed/, shorts/,
# live/, v/. Anything that survives is treated as opaque.
_YT_ID_RE = re.compile(
    r"(?:v=|youtu\.be/|/embed/|/shorts/|/live/|/v/)([A-Za-z0-9_-]{11})"
)


def _extract_video_id(url: str) -> Optional[str]:
    m = _YT_ID_RE.search(url or "")
    return m.group(1) if m else None


def _pick_thumbnail(info: dict, video_id: Optional[str]) -> Optional[str]:
    """Highest-resolution thumbnail from yt-dlp's list, falling back to the
    predictable maxresdefault URL when we have the video id."""
    thumbs = info.get("thumbnails") or []
    if thumbs:
        # yt-dlp orders low → high; pick highest with a real URL.
        for t in reversed(thumbs):
            if t.get("url"):
                return t["url"]
    if video_id:
        return f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg"
    return info.get("thumbnail")


@ingest_router.post("/youtube")
async def ingest_youtube(body: IngestUrlRequest, _: UserSession = Depends(require_auth)):
    url = body.url.strip()
    if not _is_youtube_url(url):
        raise HTTPException(400, "URL YouTube attendue")
    try:
        info = await _run_bounded(
            _extract_youtube_info, url,
            semaphore=_yt_info_semaphore,
            timeout=_YT_INFO_TIMEOUT,
            queue_timeout=30,
            detail="Lecture de la vidéo trop longue, réessaie",
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"Impossible de lire la vidéo : {e}")

    title = info.get("title") or url
    description = (info.get("description") or "").strip()
    uploader = info.get("uploader") or info.get("channel") or ""
    duration = info.get("duration")
    upload_date = info.get("upload_date")  # YYYYMMDD
    webpage_url = info.get("webpage_url") or url
    video_id = _extract_video_id(webpage_url) or _extract_video_id(url)
    thumbnail = _pick_thumbnail(info, video_id)

    # Chapters — preserve start_time so the UI can jump to them and the
    # report generator can anchor its structure on them.
    raw_chapters = (info.get("chapters") or [])[:500]
    chapters: list[dict] = []
    for c in raw_chapters:
        t = (c.get("title") or "").strip()
        if not t:
            continue
        start = c.get("start_time")
        chapters.append({
            "title": t,
            "start_time": float(start) if start is not None else None,
            "end_time": float(c["end_time"]) if c.get("end_time") is not None else None,
        })

    # Transcript: fetch a caption track and parse it — both a plain text form
    # (backward compat) and a timestamped segment list (for the report + UI).
    transcript = ""
    transcript_segments: list[dict] = []
    track = _pick_caption_track(info)
    if track:
        cap_url, ext = _caption_fmt_url(track)
        if cap_url:
            try:
                r = await get_public_url(
                    cap_url, timeout=20, headers={"User-Agent": _UA},
                    max_bytes=16 * 1024 * 1024,
                )
                r.raise_for_status()
                if ext == "json3":
                    payload = r.json()
                    transcript = parse_json3_captions(payload)
                    transcript_segments = parse_json3_segments(payload)
                else:
                    transcript = parse_vtt_captions(r.text)
                    transcript_segments = parse_vtt_segments(r.text)
            except Exception:
                transcript = ""
                transcript_segments = []
    transcript_segments = _cap_segments(transcript_segments)

    # Assemble the Markdown body. Timestamped transcript ([MM:SS] anchors) so
    # the report generator has verifiable source moments and the UI can turn
    # them into clickable jumps.
    md: list[str] = []
    if description:
        md.append("## Description\n\n" + description)
    if chapters:
        md.append("## Chapitres\n\n" + "\n".join(
            f"- [{format_hms(c['start_time'])}] {c['title']}" if c.get("start_time") is not None
            else f"- {c['title']}"
            for c in chapters
        ))
    if transcript_segments:
        formatted = segments_to_markdown(transcript_segments)
        md.append("## Transcription\n\n" + formatted[:_MAX_CHARS])
    elif transcript:
        md.append("## Transcription\n\n" + transcript[:_MAX_CHARS])
    else:
        md.append(
            "> [!NOTE]\n> Aucun sous-titre disponible pour cette vidéo. "
            "Utilise « Transcrire localement » pour lancer Whisper."
        )

    return {
        "title": title,
        "markdown": "\n\n".join(md),
        "metadata": {
            "source_url": webpage_url,
            "video_id": video_id,
            "thumbnail": thumbnail,
            "author": uploader,
            "duration": duration,
            "upload_date": upload_date,
            "chapters": chapters,
            "has_transcript": bool(transcript_segments or transcript),
            "transcript_segments": transcript_segments,
        },
        "source_type": "youtube",
    }


# ── YouTube — Whisper fallback (Phase 2) ────────────────────────────────────
# When a video has no captions, download its audio and transcribe it locally
# with faster-whisper. Model is fetched from HuggingFace on first use (~small =
# 465 MB) and cached; everything runs on-device, nothing leaves the machine.

_WHISPER_MODEL_NAME = os.getenv("WHISPER_MODEL", "small")
_whisper_pipeline = None  # lazily-loaded singleton (model + batched-inference wrapper)

# Serializes whisper compute across concurrent requests (batch uploads, multiple
# tabs...). Running two transcriptions at once doesn't parallelize on CPU — it
# just makes both slower (measured: forcing more threads caused SMT contention).
# Queuing them one at a time is strictly faster in aggregate.
_whisper_lock = asyncio.Lock()


def _get_whisper():
    global _whisper_pipeline
    if _whisper_pipeline is None:
        from faster_whisper import BatchedInferencePipeline, WhisperModel
        model = WhisperModel(_WHISPER_MODEL_NAME, device="cpu", compute_type="int8")
        # Batching VAD-detected speech chunks through one pipeline beats plain
        # sequential decoding on CPU — measured ~2.2x throughput on a 6-core/12-thread
        # Ryzen (15.3x realtime vs 6.9x for the "small" model). Forcing more
        # cpu_threads instead made things *slower* (SMT contention on int8 GEMM).
        _whisper_pipeline = BatchedInferencePipeline(model=model)
    return _whisper_pipeline


def _download_audio(url: str) -> str:
    """Download bestaudio to a temp file, return its path (caller cleans up).

    Bounded before the first byte: metadata first (live / > 2 h
    rejected without downloading), disk reservation for the worst
    case, and yt-dlp's own max_filesize so a format larger than the
    cap is never fetched. A failed download removes its temp dir
    (it used to leak).
    """
    import yt_dlp

    tmpdir = tempfile.mkdtemp(prefix="alcove_yt_")
    opts = {
        **_ytdlp_base_opts(),
        "format": "bestaudio/best",
        "outtmpl": os.path.join(tmpdir, "audio.%(ext)s"),
        "max_filesize": _YT_MAX_FILESIZE_BYTES,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            _check_youtube_duration(info)
            with _disk_reservation(_YT_MAX_FILESIZE_BYTES, tmpdir):
                info = ydl.extract_info(url, download=True)
            path = ydl.prepare_filename(info)
        if not os.path.isfile(path) or os.path.getsize(path) > _YT_MAX_FILESIZE_BYTES:
            raise ValueError(
                "Audio de la vidéo trop volumineux pour la transcription "
                f"(max {_YT_MAX_FILESIZE_BYTES // (1024 * 1024)} Mio)."
            )
        return path
    except BaseException:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise


async def _download_audio_bounded(url: str) -> str:
    """_download_audio under the download semaphore + total timeout.
    Duration/size rejections surface as 422, disk quota as 507."""
    try:
        return await _run_bounded(
            _download_audio, url,
            semaphore=_download_semaphore,
            timeout=_YT_DOWNLOAD_TIMEOUT,
            queue_timeout=_DOWNLOAD_QUEUE_TIMEOUT,
            detail="Téléchargement de l'audio trop long, réessaie",
        )
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(422, str(e))


def _probe_media_duration(path: str) -> Optional[float]:
    """Container duration in seconds via PyAV metadata, or None.

    Cheap header read (no decode): faster-whisper decodes the whole
    file to 16 kHz float32 before transcribing (~460 MB for 2 h), so
    the duration cap has to bite before that decode, not after.
    PyAV ships with faster-whisper; any probe failure returns None
    and the post-decode info.duration check remains as backstop.
    """
    try:
        import av

        with av.open(path) as container:
            if container.duration:
                return container.duration / 1_000_000
            for stream in container.streams:
                if stream.duration and stream.time_base:
                    return float(stream.duration * stream.time_base)
    except Exception:
        log_best_effort_failure(logger, "media_duration_probe")
        return None
    return None


def _check_transcribe_duration(duration: Optional[float]) -> None:
    if duration and duration > _MAX_TRANSCRIBE_SECONDS:
        raise ValueError(
            f"Audio trop long ({int(duration // 60)} min, "
            f"max {_MAX_TRANSCRIBE_SECONDS // 60} min pour la transcription)."
        )


def _run_whisper(path: str, diarize: bool = False) -> dict:
    """Blocking: run Whisper on a local audio/video file. Run me in a threadpool.

    Returns both the concatenated transcript (backward compat) AND the
    per-segment timing, so downstream consumers can:
      - Show a jump-to-timestamp UI in the note
      - Feed a *timestamped* transcript to the LLM report generator so it can
        cite moments the reader can verify

    If `diarize=True` we additionally run pyannote (lazily) and stamp each
    segment with a speaker label. Silently degrades to `diarized=False` if
    pyannote isn't installed / no HF_TOKEN — the transcript still comes back,
    just without speaker labels.
    """
    _check_transcribe_duration(_probe_media_duration(path))
    pipeline = _get_whisper()
    # `faster_whisper.Segment` is a NamedTuple: (start, end, text, ...)
    segments_iter, info = pipeline.transcribe(path, vad_filter=True, batch_size=16)
    # Backstop for containers whose header lied or was unreadable.
    _check_transcribe_duration(getattr(info, "duration", None))
    segments = []
    total_chars = 0
    for seg in segments_iter:
        text = (seg.text or "").strip()
        if not text:
            continue
        total_chars += len(text)
        if total_chars > _MAX_TRANSCRIPT_CHARS:
            # Stopping iteration also stops the remaining decode work.
            logger.warning("transcript truncated at %d chars", _MAX_TRANSCRIPT_CHARS)
            break
        segments.append(
            {"start": float(seg.start or 0.0), "end": float(seg.end or 0.0), "text": text}
        )

    diarized = False
    speaker_count = 0
    if diarize and segments:
        from services import diarization
        available, reason = diarization.is_available()
        if not available:
            logger.info("diarization requested but unavailable: %s", reason)
        else:
            try:
                turns = diarization.diarize_file(path)
                fused = diarization.fuse_segments_with_speakers(segments, turns)
                segments, _ = diarization.relabel_speakers_readable(fused, turns)
                speaker_count = len({s.get("speaker") for s in segments if s.get("speaker")})
                diarized = True
                logger.info("diarization done: %d speakers over %d segments", speaker_count, len(segments))
            except Exception:
                logger.exception("diarization failed — returning transcript without speakers")

    text = " ".join(s["text"] for s in segments).strip()
    return {
        "transcript": text,
        "segments": segments,
        "language": info.language,
        "model": _WHISPER_MODEL_NAME,
        "diarized": diarized,
        "speaker_count": speaker_count,
    }


def _whisper_transcribe(url: str, diarize: bool = False) -> dict:
    """Blocking: download audio + run Whisper. Run me in a threadpool."""
    path = _download_audio(url)
    try:
        return _run_whisper(path, diarize=diarize)
    finally:
        shutil.rmtree(os.path.dirname(path), ignore_errors=True)


async def _transcribe_bounded(path: str, diarize: bool = False) -> dict:
    """Whisper under the serializing lock and a hard timeout.

    The lock is held until the worker thread actually ends (see
    _run_bounded), so a timed-out transcription cannot overlap the
    next one on CPU. Duration rejections surface as 422.
    """
    try:
        return await _run_bounded(
            _run_whisper, path, diarize,
            semaphore=_whisper_lock,
            timeout=_WHISPER_TIMEOUT,
            detail="Transcription trop longue, abandonnée",
        )
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(422, str(e))


class TranscribeRequest(IngestUrlRequest):
    diarize: bool = False


@ingest_router.post("/youtube/transcribe")
async def youtube_transcribe(body: TranscribeRequest, user: UserSession = Depends(require_auth)):
    """Local Whisper transcription for a video that has no captions.

    Accepts `diarize: true` to additionally identify speaker turns via
    pyannote (opt-in — requires pyannote.audio + HF_TOKEN, see
    services/diarization.py). Diarization silently degrades if unavailable;
    the response's `diarized` field tells the caller whether labels were set.
    """
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        raise HTTPException(
            501, "faster-whisper n'est pas installé (pip install faster-whisper).",
        )
    url = body.url.strip()
    if not _is_youtube_url(url):
        raise HTTPException(400, "URL YouTube attendue")
    try:
        await charge_user(user.id)
        async with inference_slot(user.id):
            # Download (bounded, parallel pool) outside the Whisper
            # lock: holding the serial compute lock across a network
            # download used to block every other transcription.
            path = await _download_audio_bounded(url)
            try:
                result = await _transcribe_bounded(path, body.diarize)
            finally:
                shutil.rmtree(os.path.dirname(path), ignore_errors=True)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"Transcription échouée : {e}")
    if not result.get("transcript"):
        raise HTTPException(422, "Transcription vide")
    return result


# ── Local audio/video upload — Whisper transcription ────────────────────────

# Upload cap (_MAX_MEDIA_BYTES, defined with the lot-E bounds above):
# 2 GiB by default everywhere — router, upload-cap middleware and the
# prod compose file now agree. The old 20 GiB code default only ever
# applied where no env was set, i.e. exactly where a safe default
# matters, and a <= 2 h transcription source fits well under 2 GiB.
# Operators with raw camera footage raise MEDIA_MAX_MB explicitly;
# concurrent spool is capped in services/upload_cap.py either way.
_MEDIA_EXTS = {
    ".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".wma",
    ".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v",
}


async def _save_upload_capped(file: UploadFile, max_bytes: int) -> tuple[str, str]:
    """Stream the upload to a temp file, aborting early past max_bytes (no full
    in-memory buffering — matters here since inputs can be multi-GB videos).

    Starlette already spooled the multipart body to disk before this
    endpoint ran, so this copy is a *second* on-disk copy: reserve
    its size against free disk before writing (507 if it would not
    fit with the operator reserve), and refuse an over-cap declared
    size without reading a byte.
    """
    size = getattr(file, "size", None)
    if size is not None and size > max_bytes:
        raise HTTPException(413, f"Fichier trop volumineux (max {max_bytes // 1_000_000} Mo).")
    ext = os.path.splitext(file.filename or "media")[1].lower()
    tmpdir = tempfile.mkdtemp(prefix="alcove_media_")
    path = os.path.join(tmpdir, f"media{ext}")
    total = 0
    try:
        with _disk_reservation(size if size is not None else max_bytes, tmpdir):
            with open(path, "wb") as out:
                while chunk := await file.read(1024 * 1024):
                    total += len(chunk)
                    if total > max_bytes:
                        raise HTTPException(413, f"Fichier trop volumineux (max {max_bytes // 1_000_000} Mo).")
                    out.write(chunk)
    except BaseException:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    logger.info("media upload saved: filename=%r bytes_received=%d on_disk=%d", file.filename, total, os.path.getsize(path))
    return tmpdir, path


@ingest_router.post("/media/transcribe")
async def media_transcribe(
    file: UploadFile = File(...),
    diarize: bool = Form(False),
    user: UserSession = Depends(require_auth),
):
    """Local Whisper transcription for an uploaded audio/video file.

    `diarize=true` (multipart form field) additionally runs pyannote for
    speaker turn detection — opt-in, silently degrades if unavailable.
    """
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        raise HTTPException(
            501, "faster-whisper n'est pas installé (pip install faster-whisper).",
        )
    ext = os.path.splitext(file.filename or "media")[1].lower()
    logger.info("media_transcribe request: filename=%r content_type=%r diarize=%s",
                file.filename, file.content_type, diarize)
    if ext not in _MEDIA_EXTS:
        raise HTTPException(415, f"Format non supporté : {ext or 'inconnu'}")
    if file.size is not None and file.size > _MAX_MEDIA_BYTES:
        raise HTTPException(
            413, f"Fichier trop volumineux (max {_MAX_MEDIA_BYTES // 1_000_000} Mo)."
        )
    # Charge before the multi-GB copy: an over-quota user should not
    # get the disk work first and the refusal after.
    await charge_user(user.id)
    tmpdir, path = await _save_upload_capped(file, _MAX_MEDIA_BYTES)
    try:
        async with inference_slot(user.id):
            result = await _transcribe_bounded(path, diarize)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"Transcription échouée : {e}")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    if not result.get("transcript"):
        raise HTTPException(422, "Transcription vide")
    return result


# ── Podcast / audio URL — Whisper transcription ─────────────────────────────
# A direct audio file URL (mp3/m4a/ogg/…) or a podcast RSS feed URL (the
# latest episode's <enclosure> is taken). Episode URLs behind trackers often
# carry no extension, so unknown URLs are fetched once and sniffed by
# Content-Type. Every fetch goes through the SSRF-pinned public_http
# helpers — never a raw httpx/yt-dlp download of a user-supplied URL.
# The episode itself streams straight to a temp file under the
# download semaphore and a disk reservation taken before the fetch
# (it used to sit in RAM, up to the 200 MiB cap, per concurrent
# request). Honest limits: one episode per feed (the latest), no
# Apple/Spotify page scraping (those need their APIs).

_AUDIO_URL_EXTS = {".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".flac"}
_FEED_EXTS = {".rss", ".xml", ".atom"}
_AUDIO_CT_EXT = {
    "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a",
    "audio/aac": ".aac", "audio/ogg": ".ogg", "audio/opus": ".opus",
    "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/flac": ".flac",
}
# _AUDIO_URL_MAX_BYTES is defined with the lot-E bounds at the top.
_FEED_MAX_BYTES = 5 * 1024 * 1024


def _url_ext(url: str) -> str:
    return os.path.splitext(urlsplit(url).path)[1].lower()


def classify_audio_url(url: str) -> Optional[str]:
    """'audio' | 'feed' | None (unknown — caller sniffs Content-Type)."""
    ext = _url_ext(url)
    if ext in _AUDIO_URL_EXTS:
        return "audio"
    path = urlsplit(url).path.lower()
    if ext in _FEED_EXTS or path.rstrip("/").endswith(("/feed", "/rss")):
        return "feed"
    return None


def _title_from_audio_url(url: str) -> str:
    name = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    name = os.path.splitext(name)[0].replace("-", " ").replace("_", " ").strip()
    return name[:200] or (urlsplit(url).hostname or "Audio")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(el, names: tuple) -> str:
    for child in el:
        if _local(child.tag) in names and (child.text or "").strip():
            return child.text.strip()
    return ""


def parse_podcast_feed(xml_bytes: bytes) -> Optional[dict]:
    """Latest episode of an RSS/Atom podcast feed → metadata dict, or None.

    Pure function (no I/O) so it is unit-testable. Namespace-agnostic: tags
    are matched by local name, which covers RSS 2.0 + itunes: and Atom.
    """
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    channel = next((e for e in root.iter() if _local(e.tag) in ("channel", "feed")), root)
    show_title = _child_text(channel, ("title",))
    author = _child_text(channel, ("author", "managingeditor", "name"))
    for item in channel.iter():
        if _local(item.tag) not in ("item", "entry"):
            continue
        enclosure = None
        for child in item:
            if _local(child.tag) == "enclosure" and child.get("url"):
                enclosure = child
                break
            if _local(child.tag) == "link" and (child.get("type") or "").startswith("audio/"):
                enclosure = child
                break
        if enclosure is None:
            continue
        audio_url = enclosure.get("url") or enclosure.get("href") or ""
        if not audio_url.startswith(("http://", "https://")):
            continue
        published = _child_text(item, ("pubdate", "published", "updated", "date"))
        upload_date = ""
        try:
            upload_date = parsedate_to_datetime(published).strftime("%Y%m%d")
        except Exception:
            m = re.match(r"(\d{4})-(\d{2})-(\d{2})", published or "")
            upload_date = "".join(m.groups()) if m else ""
        description = re.sub(r"<[^>]+>", " ", _child_text(item, ("description", "summary", "subtitle")))
        return {
            "title": (_child_text(item, ("title",)) or show_title or _title_from_audio_url(audio_url))[:200],
            "show_title": show_title,
            "author": (_child_text(item, ("author", "creator")) or author)[:200],
            "audio_url": audio_url,
            "upload_date": upload_date,
            "description": _html_unescape(re.sub(r"\s+", " ", description)).strip()[:2000],
        }
    return None


async def _stream_audio_to(url: str, path: str) -> tuple[dict, int]:
    """Stream one audio URL to ``path``. Returns (headers, bytes)."""
    with open(path, "wb") as handle:
        status, headers, written = await get_public_url_to_file(
            url, handle, timeout=300, headers={"User-Agent": _UA},
            max_bytes=_AUDIO_URL_MAX_BYTES,
        )
    if status >= 400:
        raise HTTPException(
            502, f"Impossible de récupérer l'audio (HTTP {status})"
        )
    return headers, written


async def _fetch_audio_source(url: str) -> dict:
    """Resolve + download an audio/podcast URL to a temp file.

    Returns metadata plus {tmpdir, path, size}; the caller owns the
    temp dir and must remove it. Bounded by the shared download
    semaphore (queue deadline included) and a worst-case disk
    reservation taken before the first fetch, so concurrent episode
    downloads cannot fill the disk or each pin 200 MiB of RAM.
    """
    kind = classify_audio_url(url)
    async with _semaphore_slot(
        _download_semaphore, _DOWNLOAD_QUEUE_TIMEOUT,
        "Trop de téléchargements simultanés, réessaie dans un instant",
    ):
        tmpdir = tempfile.mkdtemp(prefix="alcove_audio_")
        try:
            with _disk_reservation(_AUDIO_URL_MAX_BYTES, tmpdir):
                return await _fetch_audio_source_inner(url, kind, tmpdir)
        except BaseException:
            shutil.rmtree(tmpdir, ignore_errors=True)
            raise


async def _fetch_audio_source_inner(url: str, kind: Optional[str], tmpdir: str) -> dict:
    raw_path = os.path.join(tmpdir, "audio.bin")

    def finish(meta: dict, ext: str, size: int) -> dict:
        ext = ext if ext in _AUDIO_URL_EXTS else ".mp3"
        path = os.path.join(tmpdir, f"audio{ext}")
        os.replace(raw_path, path)
        return {**meta, "tmpdir": tmpdir, "path": path, "size": size, "ext": ext}

    if kind == "feed":
        resp = await get_public_url(url, timeout=30, max_bytes=_FEED_MAX_BYTES)
        feed = parse_podcast_feed(resp.content)
        if feed is None:
            raise HTTPException(422, "Flux podcast illisible ou sans épisode audio.")
        headers, written = await _stream_audio_to(feed["audio_url"], raw_path)
        ctype = (headers.get("content-type") or "").split(";")[0].strip().lower()
        return finish(
            {**feed, "feed_url": url, "source_url": feed["audio_url"]},
            _url_ext(feed["audio_url"]) or _AUDIO_CT_EXT.get(ctype, ".mp3"),
            written,
        )

    headers, written = await _stream_audio_to(url, raw_path)
    ctype = (headers.get("content-type") or "").split(";")[0].strip().lower()
    if kind is None:
        with open(raw_path, "rb") as handle:
            head = handle.read(200)
        if "xml" in ctype or head.lstrip().startswith(b"<"):
            # Sniffed a feed: only parse it under the feed cap, never
            # as a 200 MiB XML document.
            feed = None
            if written <= _FEED_MAX_BYTES:
                with open(raw_path, "rb") as handle:
                    feed = parse_podcast_feed(handle.read())
            if feed is not None:
                headers, written = await _stream_audio_to(feed["audio_url"], raw_path)
                return finish(
                    {**feed, "feed_url": url, "source_url": feed["audio_url"]},
                    _url_ext(feed["audio_url"]) or ".mp3",
                    written,
                )
        if not (ctype.startswith("audio/") or ctype == "application/octet-stream"):
            raise HTTPException(
                415,
                "URL ni audio direct ni flux podcast RSS. Colle le lien du fichier "
                "audio (.mp3, .m4a…) ou du flux RSS du podcast.",
            )
    return finish(
        {
            "title": _title_from_audio_url(url), "author": "", "description": "",
            "upload_date": "", "feed_url": None, "source_url": url,
        },
        _url_ext(url) or _AUDIO_CT_EXT.get(ctype, ".mp3"),
        written,
    )


class AudioIngestRequest(TranscribeRequest):
    pass


@ingest_router.post("/audio")
async def ingest_audio(body: AudioIngestRequest, user: UserSession = Depends(require_auth)):
    """Podcast/audio URL → timestamped Whisper transcript pad payload.

    Same response shape as /youtube so the frontend summary / flashcards /
    RAG actions apply unchanged. Transcription is local faster-whisper.
    """
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        raise HTTPException(501, "faster-whisper n'est pas installé (pip install faster-whisper).")
    url = body.url.strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(400, "URL http(s) attendue")
    source = await _fetch_audio_source(url)
    try:
        if not source["size"]:
            raise HTTPException(422, "Fichier audio vide")
        await charge_user(user.id)
        async with inference_slot(user.id):
            result = await _transcribe_bounded(source["path"], body.diarize)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"Transcription échouée : {e}")
    finally:
        shutil.rmtree(source["tmpdir"], ignore_errors=True)
    segments = result.get("segments") or []
    if not result.get("transcript"):
        raise HTTPException(422, "Transcription vide")
    md = [f"# {source['title']}"]
    if source.get("description"):
        md.append(source["description"])
    md.append("## Transcription\n\n" + (segments_to_markdown(segments) or result["transcript"])[:_MAX_CHARS])
    return {
        "title": source["title"],
        "markdown": "\n\n".join(md),
        "metadata": {
            "source_url": source["source_url"],
            "feed_url": source.get("feed_url"),
            "author": source.get("author") or None,
            "description": source.get("description") or None,
            "upload_date": source.get("upload_date") or None,
            "duration": int(segments[-1]["end"]) if segments else None,
            "language": result.get("language"),
            "has_transcript": True,
            "transcript_segments": segments,
            "diarized": result.get("diarized", False),
        },
        "source_type": "audio",
    }


# ── Unified file ingestion (markitdown) ─────────────────────────────────────
#
# Routes any uploaded file to the best available extractor and returns clean
# Markdown. Covers docx/pptx/xlsx/epub/html/csv/json out of the box; falls back
# to the existing pypdf pipeline for PDFs (markitdown's PDF path is optional
# and heavier). Keeps the same response shape as /pdf, /web etc. so the
# frontend can treat all ingestion sources uniformly.

_MARKITDOWN_EXT = {
    ".docx", ".doc",
    ".pptx", ".ppt",
    ".xlsx", ".xls",
    ".epub",
    ".html", ".htm",
    ".csv", ".tsv",
    ".json", ".xml",
    ".rtf",
    ".md", ".markdown", ".txt",
}


# Office/ebook formats that are zip containers: the 25 MiB upload cap
# says nothing about the expanded size markitdown will parse.
_ZIP_CONTAINER_EXTS = {".docx", ".pptx", ".xlsx", ".epub"}


def _check_zip_expansion(data: bytes, filename: str) -> None:
    """Reject zip bombs before markitdown expands them.

    Bounds entry count, total uncompressed size, and (for large
    expansions) the compression ratio, from the central directory —
    no entry is decompressed to decide. Raises RuntimeError (→ 422).
    """
    ext = os.path.splitext(filename)[1].lower()
    if ext not in _ZIP_CONTAINER_EXTS:
        return
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
    except zipfile.BadZipFile as e:
        raise RuntimeError(f"Archive {ext} illisible : {e}") from e
    if len(infos) > _ZIP_MAX_ENTRIES:
        raise RuntimeError(
            f"Archive trop complexe ({len(infos)} entrées, max {_ZIP_MAX_ENTRIES})."
        )
    uncompressed = sum(info.file_size for info in infos)
    if uncompressed > _ZIP_MAX_UNCOMPRESSED_BYTES:
        raise RuntimeError(
            "Archive trop volumineuse une fois décompressée "
            f"({uncompressed // (1024 * 1024)} Mio, "
            f"max {_ZIP_MAX_UNCOMPRESSED_BYTES // (1024 * 1024)} Mio)."
        )
    ratio = uncompressed / max(1, len(data))
    if uncompressed > 10 * 1024 * 1024 and ratio > _ZIP_MAX_RATIO:
        raise RuntimeError(
            f"Archive suspecte (ratio de compression {ratio:.0f}:1)."
        )


def _markitdown_convert(data: bytes, filename: str) -> tuple[str, str]:
    """Blocking: run markitdown on an in-memory file. Returns (title, markdown).

    Raises RuntimeError with a human message when the input can't be handled —
    caller turns that into an HTTP 422. Output is capped at _MAX_CHARS
    here, not only sliced by the caller after the fact.
    """
    _check_zip_expansion(data, filename)
    try:
        from markitdown import MarkItDown
    except ImportError as e:
        raise RuntimeError(
            "markitdown n'est pas installé côté serveur — "
            "vérifie que requirements.txt a bien été appliqué."
        ) from e
    # Persist to a NamedTemporaryFile because MarkItDown wants a path/stream
    # with a real filename to sniff the format.
    suffix = os.path.splitext(filename)[1] or ""
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(data)
        tmp_path = tmp.name
    try:
        md = MarkItDown()
        result = md.convert(tmp_path)
    except Exception as e:
        raise RuntimeError(f"markitdown a échoué : {e}") from e
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            logger.debug("Could not unlink temp file %s", tmp_path, exc_info=True)
    title = ((getattr(result, "title", None) or "").strip() or filename)[:500]
    text = (getattr(result, "text_content", None) or "").strip()
    if len(text) > _MAX_CHARS:
        text = text[:_MAX_CHARS] + "\n\n*[contenu tronqué]*"
    return title, text


@ingest_router.post("/file")
async def ingest_file(
    file: UploadFile = File(...),
    user: UserSession = Depends(require_auth),
):
    """Upload any supported document and get Markdown back.

    Routing:
      .pdf                → existing pypdf pipeline (unchanged, better tuned)
      .docx/.pptx/.xlsx/… → markitdown
      unknown extensions  → 415
    """
    filename = file.filename or "upload"
    ext = os.path.splitext(filename)[1].lower()
    data = await _read_upload_capped(file, _MAX_UPLOAD_BYTES)

    if not data:
        raise HTTPException(400, "Fichier vide")

    if ext == ".pdf":
        # Delegate to the existing PDF extractor for consistent behavior.
        title, text = await _extract_pdf_bounded(data)
        if not text.strip():
            raise HTTPException(
                422,
                "Aucun texte extractible du PDF (probablement scanné — OCR non géré).",
            )
        stored_url = await run_in_threadpool(_persist_pdf, data, user.id)
        return {
            "title": title or filename,
            "markdown": text[:_MAX_CHARS],
            "metadata": {"filename": filename, "source_url": stored_url},
            "source_type": "pdf",
        }

    if ext not in _MARKITDOWN_EXT:
        raise HTTPException(
            415,
            f"Format non supporté : {ext or '?'}. "
            f"Formats acceptés : PDF, {', '.join(sorted(_MARKITDOWN_EXT))}.",
        )

    try:
        title, text = await _run_bounded(
            _markitdown_convert, data, filename,
            semaphore=_extract_semaphore,
            timeout=_EXTRACT_TIMEOUT,
            queue_timeout=60,
            detail="Conversion du fichier trop longue, réessaie avec un fichier plus petit",
        )
    except HTTPException:
        raise
    except RuntimeError as e:
        raise HTTPException(422, str(e))

    if not text.strip():
        raise HTTPException(422, "Le fichier ne contient pas de texte extractible.")

    return {
        "title": title,
        "markdown": text[:_MAX_CHARS],
        "metadata": {"filename": filename},
        "source_type": ext.lstrip("."),
    }
