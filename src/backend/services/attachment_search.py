"""Search inside PDF/DOCX/EPUB attachments embedded in pads (#466).

Alcove has no file-storage upload endpoint: attachments live inline
in pad data as base64 ``data:`` URIs (document Markdown, kanban /
gantt card attachments). This module indexes exactly those bytes --
locally, with the extractors already shipped (pypdf for PDF, the
standard library for DOCX) -- and nothing else:

* external attachment URLs are never fetched (no SSRF surface, no
  freshness lie), and the owner-only persisted ingest PDF
  (``/api/ingest/pdf-file/…``) is not indexed under its pad: pad
  readers may read the extracted note, not the owner's original
  file, so indexing it would widen access past the pad boundary;
* extraction is bounded in bytes, pages/paragraphs, characters,
  chunks and attachments per pad, and runs off the event loop under
  a single-slot semaphore, debounced like semantic indexing;
* only current pad content is indexed. Re-indexing replaces the
  pad's chunks wholesale, so removing an attachment removes its
  text; version history is never indexed;
* search joins the parent pad and applies the exact pad read
  boundary (``PadQueryService.readable_filter`` on PostgreSQL:
  owner, direct/folder grants, legacy whitelist, public, workspace
  scope, trash excluded). A chunk is visible iff its pad is.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import io
import logging
import os
import re
import zipfile
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Optional
from uuid import UUID, uuid4
import xml.etree.ElementTree as ET

from services.hybrid_search import fold

logger = logging.getLogger(__name__)

PDF_MIME = "application/pdf"
DOCX_MIME = (
    "application/vnd.openxmlformats-officedocument"
    ".wordprocessingml.document"
)
EPUB_MIME = "application/epub+zip"
SUPPORTED_MIMES = frozenset({PDF_MIME, DOCX_MIME, EPUB_MIME})

# Bounds. One pad's data is capped at 2 MB on write, so a single
# embedded attachment cannot legitimately exceed ~1.5 MB decoded;
# the byte cap below only bites on legacy/oversized pads. Pages and
# characters mirror the ingest extractor's order of magnitude, cut
# to what search needs: citations, not a second copy of the file.
MAX_ATTACHMENT_BYTES = 2_500_000
MAX_ATTACHMENTS_PER_PAD = 20
MAX_PDF_PAGES = 200
MAX_DOCX_PARAGRAPHS = 20_000
MAX_CHARS_PER_ATTACHMENT = 200_000
MAX_CHUNK_CHARS = 1_800
MAX_CHUNKS_PER_ATTACHMENT = 160
MAX_WALK_NODES = 10_000
# DOCX is a zip container: same zip-bomb guards as ingest, tighter.
_ZIP_MAX_ENTRIES = 500
_ZIP_MAX_UNCOMPRESSED_BYTES = 32 * 1024 * 1024
_ZIP_MAX_RATIO = 100

ENABLED = os.getenv("ATTACHMENT_SEARCH_INDEXING", "true").strip().lower() != "false"
try:
    DEBOUNCE_SECONDS = max(
        0.0, float(os.getenv("ATTACHMENT_SEARCH_DEBOUNCE_SECONDS", "2"))
    )
except ValueError:
    DEBOUNCE_SECONDS = 2.0

_MD_DATA_LINK_RE = re.compile(
    r'(!?)\[([^\]]*)\]\(\s*(data:[^)\s]+?)(?:\s+"[^"]*")?\s*\)'
)
_HTML_DATA_ATTR_RE = re.compile(
    r"""(?:src|href)\s*=\s*["'](data:[^"']+)["']""", re.IGNORECASE
)
_DATA_URI_RE = re.compile(r"data:([^;,]*)(;base64)?,(.*)$", re.IGNORECASE | re.DOTALL)
_UNSAFE_NAME_CHARS = re.compile(r'[/\\<>:\"|?*\x00-\x1f]')


@dataclass(frozen=True)
class AttachmentSource:
    name: str
    mime: str
    raw: bytes
    sha256: str


@dataclass(frozen=True)
class ExtractedSection:
    page: Optional[int]
    section: Optional[str]
    text: str


def _safe_name(label: str, mime: str) -> str:
    ext = "pdf" if mime == PDF_MIME else "epub" if mime == EPUB_MIME else "docx"
    base = str(label or "").replace("\\", "/").split("/")[-1].strip()
    stem = base.rpartition(".")[0] if "." in base else base
    stem = _UNSAFE_NAME_CHARS.sub("-", stem).strip(" .-")[:200]
    return f"{stem or 'attachment'}.{ext}"


def _decode_data_uri(uri: str, label: str) -> Optional[AttachmentSource]:
    body = uri.partition("#")[0]
    match = _DATA_URI_RE.match(body)
    if not match or not match.group(2):
        return None
    mime = (match.group(1) or "").lower()
    if mime not in SUPPORTED_MIMES:
        # A kanban attachment may carry a generic mime with a .docx
        # name; trust the name only for the supported types and
        # let the extractor verify the bytes (zip / %PDF) anyway.
        lowered = str(label or "").lower()
        if lowered.endswith(".pdf"):
            mime = PDF_MIME
        elif lowered.endswith(".epub"):
            mime = EPUB_MIME
        elif lowered.endswith(".docx"):
            mime = DOCX_MIME
        else:
            return None
    payload = match.group(3)
    # Bound before decoding: base64 expands by 4/3.
    if len(payload) > (MAX_ATTACHMENT_BYTES * 4 // 3 + 1024):
        return None
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return None
    if not raw or len(raw) > MAX_ATTACHMENT_BYTES:
        return None
    if mime == PDF_MIME and not raw.startswith(b"%PDF"):
        return None
    if mime in (DOCX_MIME, EPUB_MIME) and not raw.startswith(b"PK\x03\x04"):
        return None
    return AttachmentSource(
        name=_safe_name(label, mime),
        mime=mime,
        raw=raw,
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def discover_attachments(pad_type: str, data: Any) -> list[AttachmentSource]:
    """Embedded PDF/DOCX/EPUB attachments of one pad, deduped by content.

    Document pads: Markdown/HTML data-URI destinations (a data URI
    quoted in prose/code is not an attachment). Structured pads:
    ``attachments`` lists (kanban cards, gantt tasks) whose URL is a
    data URI. External URLs are returned by neither path.
    """
    found: list[tuple[str, str]] = []  # (label, uri)
    if isinstance(data, dict) and pad_type == "document":
        content = data.get("content")
        if isinstance(content, str):
            for match in _MD_DATA_LINK_RE.finditer(content):
                found.append((match.group(2), match.group(3)))
            for match in _HTML_DATA_ATTR_RE.finditer(content):
                found.append(("", match.group(1)))

    # Bounded walk for structured attachments, any pad type (a
    # document pad has none, a kanban/gantt pad has no Markdown).
    nodes = 0
    stack: list[Any] = [data]
    while stack and nodes < MAX_WALK_NODES:
        node = stack.pop()
        nodes += 1
        if isinstance(node, dict):
            attachments = node.get("attachments")
            if isinstance(attachments, list):
                for item in attachments[:MAX_ATTACHMENTS_PER_PAD]:
                    if isinstance(item, dict):
                        url = item.get("url")
                        if isinstance(url, str) and url.startswith("data:"):
                            found.append((str(item.get("name") or ""), url))
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)

    sources: list[AttachmentSource] = []
    seen: set[str] = set()
    for label, uri in found:
        source = _decode_data_uri(uri, label)
        if source is None or source.sha256 in seen:
            continue
        seen.add(source.sha256)
        sources.append(source)
        if len(sources) >= MAX_ATTACHMENTS_PER_PAD:
            break
    return sources


def extract_pdf_sections(raw: bytes) -> list[ExtractedSection]:
    """One section per page (1-based), bounded pages and characters."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(raw))
    sections: list[ExtractedSection] = []
    total = 0
    for index, page in enumerate(reader.pages):
        if index >= MAX_PDF_PAGES or total >= MAX_CHARS_PER_ATTACHMENT:
            break
        try:
            text = (page.extract_text() or "").strip()
        except Exception:
            text = ""
        if not text:
            continue
        text = text[: MAX_CHARS_PER_ATTACHMENT - total]
        total += len(text)
        sections.append(ExtractedSection(page=index + 1, section=None, text=text))
    return sections


_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_HEADING_STYLE_RE = re.compile(r"^(?:heading|titre)\s*([1-6])$", re.IGNORECASE)


def extract_docx_sections(raw: bytes) -> list[ExtractedSection]:
    """Paragraphs grouped under their heading, bounded throughout.

    Parsed with the standard library (zipfile + ElementTree) rather
    than markitdown: search needs the heading each paragraph sits
    under as its citation anchor, which a flat Markdown conversion
    loses. Zip-expansion guards run before any entry is inflated.
    """
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        infos = archive.infolist()
        if len(infos) > _ZIP_MAX_ENTRIES:
            raise ValueError("docx: too many zip entries")
        uncompressed = sum(info.file_size for info in infos)
        if uncompressed > _ZIP_MAX_UNCOMPRESSED_BYTES:
            raise ValueError("docx: uncompressed size over cap")
        if uncompressed > 10 * 1024 * 1024 and uncompressed / max(1, len(raw)) > _ZIP_MAX_RATIO:
            raise ValueError("docx: suspicious compression ratio")
        try:
            document_xml = archive.read("word/document.xml")
        except KeyError as exc:
            raise ValueError("docx: word/document.xml missing") from exc
    if len(document_xml) > _ZIP_MAX_UNCOMPRESSED_BYTES:
        raise ValueError("docx: document.xml over cap")

    root = ET.fromstring(document_xml)
    sections: list[ExtractedSection] = []
    current_heading: Optional[str] = None
    current_parts: list[str] = []
    total = 0

    def flush() -> None:
        text = "\n".join(current_parts).strip()
        if text:
            sections.append(
                ExtractedSection(page=None, section=current_heading, text=text)
            )

    paragraphs = 0
    for paragraph in root.iter(f"{_W_NS}p"):
        paragraphs += 1
        if paragraphs > MAX_DOCX_PARAGRAPHS or total >= MAX_CHARS_PER_ATTACHMENT:
            break
        style = None
        style_el = paragraph.find(f"{_W_NS}pPr/{_W_NS}pStyle")
        if style_el is not None:
            style = style_el.get(f"{_W_NS}val") or ""
        text = "".join(
            node.text or "" for node in paragraph.iter(f"{_W_NS}t")
        ).strip()
        if not text:
            continue
        text = text[: MAX_CHARS_PER_ATTACHMENT - total]
        total += len(text)
        if style and _HEADING_STYLE_RE.match(style.strip()):
            flush()
            current_parts = []
            current_heading = text[:500]
            current_parts.append(text)
        else:
            current_parts.append(text)
    flush()
    return sections


def extract_sections(source: AttachmentSource) -> list[ExtractedSection]:
    if source.mime == PDF_MIME:
        return extract_pdf_sections(source.raw)
    if source.mime == EPUB_MIME:
        from services.epub import read_epub
        try:
            return read_epub(source.raw)
        except Exception:
            logger.info("Invalid EPUB")
            return []
    return extract_docx_sections(source.raw)


def chunk_sections(
    sections: list[ExtractedSection],
) -> list[tuple[Optional[int], Optional[str], str]]:
    """Split section text into bounded chunks, anchor preserved."""
    chunks: list[tuple[Optional[int], Optional[str], str]] = []
    for section in sections:
        text = " ".join(section.text.split())
        start = 0
        while start < len(text) and len(chunks) < MAX_CHUNKS_PER_ATTACHMENT:
            end = min(len(text), start + MAX_CHUNK_CHARS)
            if end < len(text):
                boundary = text.rfind(" ", start, end)
                if boundary > start:
                    end = boundary
            piece = text[start:end].strip()
            if piece:
                chunks.append((section.page, section.section, piece))
            start = end + 1 if end < len(text) else end
        if len(chunks) >= MAX_CHUNKS_PER_ATTACHMENT:
            break
    return chunks


def build_chunk_rows(pad_id: UUID, pad_type: str, data: Any) -> list[dict]:
    """Pure extraction: pad content -> chunk row dicts (no I/O).

    A corrupt attachment yields no chunks for that attachment only;
    it never fails the pad's other attachments or the write that
    scheduled indexing.
    """
    rows: list[dict] = []
    for source in discover_attachments(pad_type, data):
        try:
            chunks = chunk_sections(extract_sections(source))
        except Exception:
            logger.info(
                "Attachment extraction failed for pad %s (%s)",
                pad_id, source.mime,
            )
            continue
        for index, (page, section, text) in enumerate(chunks):
            rows.append({
                "id": uuid4(),
                "pad_id": pad_id,
                "attachment_key": source.sha256,
                "attachment_name": source.name,
                "mime": source.mime,
                "page": page,
                "section": section,
                "chunk_index": index,
                "text": text,
                "text_folded": fold(text),
            })
    return rows


async def replace_pad_attachment_index(session, pad_id: UUID, rows: list[dict]) -> int:
    """Replace one pad's chunks wholesale. Caller commits."""
    from sqlalchemy import delete as sa_delete, insert as sa_insert

    from database.models.pad_attachment_chunk_model import (
        PadAttachmentChunkStore,
    )

    await session.execute(
        sa_delete(PadAttachmentChunkStore).where(
            PadAttachmentChunkStore.pad_id == pad_id
        )
    )
    if rows:
        await session.execute(sa_insert(PadAttachmentChunkStore), rows)
    return len(rows)


async def clear_pad_attachment_index(session, pad_id: UUID) -> int:
    return await replace_pad_attachment_index(session, pad_id, [])


async def index_pad_attachments(
    pad_id: UUID, session_factory: Any = None
) -> str:
    """(Re)index one pad's attachments.

    Returns "indexed", "cleared", "skipped" (pad gone/trashed: its
    chunks are removed so a later restore re-extracts current
    content) or "stale" (pad changed during extraction; the
    scheduler's dirty flag re-runs against the newer content).
    """
    from sqlalchemy import select

    from database.database import async_session
    from database.models.pad_model import PadStore

    factory = session_factory or async_session
    async with factory() as session:
        pad = await session.get(PadStore, pad_id)
        if pad is None:
            return "skipped"
        if pad.deleted_at is not None:
            await clear_pad_attachment_index(session, pad_id)
            await session.commit()
            return "cleared"
        pad_type = pad.pad_type or "canvas"
        data = pad.data
        if isinstance(data, str):  # loose/legacy storage, SQLite harnesses
            import json

            try:
                data = json.loads(data)
            except ValueError:
                data = {}
        updated_at = pad.updated_at

    # Extraction is CPU-bound (pypdf / zip / XML): never on the loop.
    rows = await asyncio.to_thread(build_chunk_rows, pad_id, pad_type, data)

    async with factory() as session:
        current = (
            await session.execute(
                select(PadStore.updated_at, PadStore.deleted_at).where(
                    PadStore.id == pad_id
                )
            )
        ).first()
        if current is None:
            return "skipped"
        if current[1] is not None:
            await clear_pad_attachment_index(session, pad_id)
            await session.commit()
            return "cleared"
        if current[0] != updated_at:
            return "stale"
        await replace_pad_attachment_index(session, pad_id, rows)
        await session.commit()
    return "indexed" if rows else "cleared"


# --- scheduling (same coalescing pattern as services.pad_indexing) ---

_semaphore = asyncio.Semaphore(1)
_background: set[asyncio.Task] = set()
_in_flight: dict[UUID, asyncio.Task] = {}
_dirty: set[UUID] = set()


def schedule_attachment_indexing(pad_id: UUID) -> None:
    """Fire-and-forget reindex; coalesce rewrites, never block caller."""
    if not ENABLED:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    current = _in_flight.get(pad_id)
    if current is not None and not current.done():
        _dirty.add(pad_id)
        return
    task = loop.create_task(_safe_scheduled(pad_id))
    _in_flight[pad_id] = task
    _background.add(task)
    task.add_done_callback(_background.discard)


async def _safe_scheduled(pad_id: UUID) -> None:
    task = asyncio.current_task()
    try:
        while True:
            while DEBOUNCE_SECONDS > 0:
                _dirty.discard(pad_id)
                await asyncio.sleep(DEBOUNCE_SECONDS)
                if pad_id not in _dirty:
                    break
            _dirty.discard(pad_id)
            async with _semaphore:
                try:
                    outcome = await index_pad_attachments(pad_id)
                except Exception:
                    logger.warning(
                        "Attachment indexing failed for pad %s",
                        pad_id, exc_info=True,
                    )
                    outcome = "failed"
            if outcome == "stale":
                _dirty.add(pad_id)
            if pad_id not in _dirty:
                break
    finally:
        _dirty.discard(pad_id)
        if _in_flight.get(pad_id) is task:
            _in_flight.pop(pad_id, None)


# --- search ---------------------------------------------------------------

MAX_SEARCH_LIMIT = 50
# Non-PostgreSQL fallback (SQLite harnesses): readable_filter uses
# PG ``= ANY(whitelist)``, so candidates are authorised in batch
# instead. The cap bounds that path; production always takes the
# SQL boundary below, where the limit applies after authorisation.
_FALLBACK_CANDIDATE_CAP = 500


def _excerpt(text: str, folded_query: str, width: int = 240) -> str:
    folded = fold(text)
    idx = folded.find(folded_query)
    if idx == -1:
        return text[:width].strip()
    start = max(0, idx - 80)
    if start > 0:
        boundary = text.find(" ", start, idx)
        if boundary != -1:
            start = boundary + 1
    end = min(len(text), start + width)
    excerpt = text[start:end].strip()
    if start > 0:
        excerpt = f"…{excerpt}"
    if end < len(text):
        excerpt = f"{excerpt}…"
    return excerpt


async def search_attachments(
    session,
    user_id: UUID,
    query: str,
    limit: int = 20,
    workspace_id: Optional[UUID] = None,
    *, predicate=None,
) -> list[dict]:
    """Attachment chunks matching ``query`` in pads ``user_id`` reads.

    The parent pad decides visibility, exactly as pad search: owner,
    direct/folder grants, legacy whitelist, public pads, workspace
    scope, trash excluded. Results carry the citation anchor (PDF
    page / DOCX section) and the parent pad as source link target;
    payloads are bounded (``limit`` rows, short excerpts, never the
    stored chunk).
    """
    from sqlalchemy import or_, select

    from database.models.pad_attachment_chunk_model import (
        PadAttachmentChunkStore as Chunk,
    )
    from database.models.pad_model import PadStore

    folded_query = fold((query or "").strip())
    if len(folded_query) < 2 or limit < 1:
        return []
    limit = min(limit, MAX_SEARCH_LIMIT)
    escaped = (
        folded_query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    stmt = (
        select(
            Chunk.pad_id,
            PadStore.display_name,
            Chunk.attachment_name,
            Chunk.mime,
            Chunk.page,
            Chunk.section,
            Chunk.chunk_index,
            Chunk.text,
            # Fields authorize_many needs on the fallback path.
            PadStore.owner_id,
            PadStore.sharing_policy,
            PadStore.whitelist,
            PadStore.folder,
        )
        .join(PadStore, PadStore.id == Chunk.pad_id)
        .where(Chunk.text_folded.like(f"%{escaped}%", escape="\\"))
        .order_by(
            PadStore.display_name,
            Chunk.attachment_name,
            Chunk.page,
            Chunk.chunk_index,
            Chunk.id,
        )
    )
    if predicate is not None:
        stmt = stmt.where(predicate)
    bind = session.get_bind()
    is_postgres = bind is not None and bind.dialect.name == "postgresql"
    if is_postgres:
        from application.pads import PadQueryService

        stmt = stmt.where(
            PadQueryService.readable_filter(user_id, workspace_id)
        ).limit(limit)
        if predicate is not None:
            from application.pads import execute_rows_with_timeout
            rows = await execute_rows_with_timeout(session, stmt, 300) or []
        else:
            rows = (await session.execute(stmt)).all()
    else:
        stmt = stmt.where(PadStore.deleted_at.is_(None))
        if workspace_id is not None:
            stmt = stmt.where(PadStore.workspace_id == workspace_id)
        rows = (await session.execute(
            stmt.limit(_FALLBACK_CANDIDATE_CAP)
        )).all()
        if rows:
            from application.authorization import authorize_many

            pads = [
                SimpleNamespace(
                    id=row.pad_id,
                    owner_id=row.owner_id,
                    sharing_policy=row.sharing_policy,
                    whitelist=row.whitelist,
                    folder=row.folder,
                )
                for row in rows
            ]
            allowed = await authorize_many(session, user_id, pads, "read")
            rows = [row for row, ok in zip(rows, allowed) if ok][:limit]

    return [
        {
            "pad_id": str(row.pad_id),
            "pad_name": row.display_name,
            "attachment_name": row.attachment_name,
            "mime": row.mime,
            "page": row.page,
            "section": row.section,
            "excerpt": _excerpt(row.text, folded_query),
            # Source link: the parent pad, where the attachment lives.
            # The data URI itself is never shipped in search results.
            "source_pad_id": str(row.pad_id),
        }
        for row in rows
    ]


# --- backfill -------------------------------------------------------------

_BACKFILL_MARKERS = ("%data:application/epub+zip%", "%data:application/pdf%", "%wordprocessingml.document%")


async def backfill_attachment_index(
    session_factory: Any = None,
    limit: int = 50,
    after_id: Optional[UUID] = None,
) -> dict:
    """Index one bounded batch of pads carrying embedded attachments.

    Candidates are pads whose materialized ``search_text`` contains a
    PDF/DOCX/EPUB data-URI marker, walked in id order from ``after_id``
    so an operator script can loop batches resumably. Idempotent:
    indexing a pad replaces its chunks with deterministic keys, so
    re-running a batch (or the whole backfill) converges to the same
    index. Pads whose search_text was never materialized are not
    candidates here; they are indexed on their next write.
    """
    from sqlalchemy import or_, select

    from database.database import async_session
    from database.models.pad_model import PadStore

    factory = session_factory or async_session
    limit = max(1, min(limit, 500))
    async with factory() as session:
        stmt = select(PadStore.id).where(
            PadStore.deleted_at.is_(None),
            or_(*[PadStore.search_text.like(m) for m in _BACKFILL_MARKERS]),
        )
        if after_id is not None:
            stmt = stmt.where(PadStore.id > after_id)
        pad_ids = list(
            (await session.execute(
                stmt.order_by(PadStore.id).limit(limit)
            )).scalars().all()
        )
    counts: dict[str, int] = {}
    for pad_id in pad_ids:
        async with _semaphore:
            try:
                outcome = await index_pad_attachments(
                    pad_id, session_factory=factory
                )
            except Exception:
                logger.warning(
                    "Attachment backfill failed for pad %s",
                    pad_id, exc_info=True,
                )
                outcome = "failed"
        counts[outcome] = counts.get(outcome, 0) + 1
    return {
        "scanned": len(pad_ids),
        "counts": counts,
        "next_after_id": str(pad_ids[-1]) if pad_ids else None,
        "batch_limit": limit,
    }
