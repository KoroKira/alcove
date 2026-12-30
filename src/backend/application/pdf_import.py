"""Structured PDF import: headings (font-size heuristic), images and
external links mapped; internal (same-document) links and tables are
not reliably detectable from a plain PDF without a full layout engine,
so both are explicitly flagged rather than guessed (#468).

Heading detection compares each line's nominal font size (the ``Tf``
operand pypdf's ``visitor_text`` reports) against the document's most
common size; it ignores any extra scale baked into the text/graphics
matrix, so an unusually laid-out PDF can under/over-detect headings --
a known, disclosed limitation, not a silent guess. Reading order
assumes a single column per page (lines sorted top-to-bottom by
baseline Y); multi-column PDFs will interleave columns.

Only the bytes posted to this endpoint are read: no network fetch,
and (unlike ``/api/ingest/file``) nothing is persisted under a
sharable token -- the owner-only ingest PDF store is a separate,
unrelated path.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import logging
import re
from typing import Any, Optional
from uuid import UUID

from application.errors import ConflictError, ValidationError
from application.idempotency import request_hash
from application.pad_writes import PadWriteService
from application.principal import Principal

logger = logging.getLogger(__name__)

MAX_BYTES = 20 * 1024 * 1024
MAX_PAGES = 300
MAX_CONTENT_CHARS = 1_900_000
MAX_IMAGES = 30
MAX_IMAGE_BYTES = 2_000_000
MAX_ANNOTS_PER_PAGE = 500

_SAFE_SCHEME_RE = re.compile(r"^(https?|mailto):", re.IGNORECASE)
_MD_ESCAPE_RE = re.compile(r"([\\`*_\[\]<>~])")

# Ratio of a line's font size to the document's dominant ("body") size
# past which it is promoted to a heading level. Tuned loosely: most
# DOCX/PDF title hierarchies use 1.15-1.6x steps between levels.
_HEADING_RATIOS = ((1.6, 1), (1.35, 2), (1.15, 3))


def _escape_md(text: str) -> str:
    return _MD_ESCAPE_RE.sub(r"\\\1", text)


def _escape_url(url: str) -> str:
    return url.strip().replace(" ", "%20").replace("(", "%28").replace(")", "%29")


def _page_lines(page: Any) -> list[tuple[str, float]]:
    """One (text, max font size) tuple per visual line, top-to-bottom."""
    items: list[tuple[str, float, float]] = []

    def visitor(text: str, cm: Any, tm: Any, font_dict: Any, font_size: Any) -> None:
        if text and text.strip():
            try:
                y = round(float(tm[5]), 0)
            except (TypeError, IndexError, ValueError):
                y = 0.0
            items.append((text, y, float(font_size or 0)))

    try:
        page.extract_text(visitor_text=visitor)
    except Exception:
        logger.info("PDF page text extraction failed", exc_info=True)
        return []

    lines: dict[float, list[Any]] = {}
    for text, y, size in items:
        bucket = lines.setdefault(y, ["", 0.0])
        bucket[0] += text
        bucket[1] = max(bucket[1], size)
    return [
        (text.strip(), size)
        for text, size in (lines[y] for y in sorted(lines, reverse=True))
        if text.strip()
    ]


def _heading_level(size: float, body_size: float) -> Optional[int]:
    if body_size <= 0 or size <= 0:
        return None
    ratio = size / body_size
    for threshold, level in _HEADING_RATIOS:
        if ratio >= threshold:
            return level
    return None


def _render_images(page: Any, ctx: dict[str, Any], page_number: int) -> list[str]:
    blocks: list[str] = []
    try:
        images = list(page.images)
    except Exception:
        return blocks
    for img in images:
        ctx["images_seen"] += 1
        if ctx["images_embedded"] >= MAX_IMAGES:
            ctx["warnings"].append(
                f"Image non intégrée (maximum {MAX_IMAGES} images par import) : page {page_number}"
            )
            continue
        try:
            buffer = io.BytesIO()
            pil_image = img.image
            if pil_image.mode not in ("RGB", "RGBA", "L", "LA"):
                pil_image = pil_image.convert("RGB")
            pil_image.save(buffer, format="PNG")
            data = buffer.getvalue()
        except Exception:
            ctx["warnings"].append(f"Image non intégrée (décodage impossible) : page {page_number}")
            continue
        if len(data) > MAX_IMAGE_BYTES:
            ctx["warnings"].append(
                f"Image trop volumineuse ignorée : page {page_number} "
                f"({len(data) / 1_000_000:.1f} Mo, maximum {MAX_IMAGE_BYTES / 1_000_000:.1f} Mo)"
            )
            continue
        b64 = base64.b64encode(data).decode("ascii")
        blocks.append(f"![Image — page {page_number}](data:image/png;base64,{b64})")
        ctx["images_embedded"] += 1
    return blocks


def _render_links(page: Any, ctx: dict[str, Any], page_number: int) -> list[str]:
    try:
        annots = page.get("/Annots") or []
    except Exception:
        logger.info("PDF page annotation lookup failed", exc_info=True)
        return []
    urls: list[str] = []
    for index, ref in enumerate(annots):
        if index >= MAX_ANNOTS_PER_PAGE:
            break
        try:
            annot = ref.get_object()
        except AttributeError:
            annot = ref
        if not isinstance(annot, dict) or annot.get("/Subtype") != "/Link":
            continue
        action = annot.get("/A")
        if action is not None:
            try:
                action = action.get_object()
            except AttributeError:
                pass
            if isinstance(action, dict) and action.get("/S") == "/URI":
                url = str(action.get("/URI") or "").strip()
                if url and _SAFE_SCHEME_RE.match(url):
                    if url not in urls:
                        urls.append(url)
                    ctx["links_mapped"] += 1
                    continue
            ctx["links_unmapped"] += 1
            continue
        if annot.get("/Dest") is not None:
            ctx["links_unmapped"] += 1
    return [f"<{_escape_url(url)}>" for url in urls]


def convert_pdf(raw: bytes) -> dict[str, Any]:
    """Pure conversion: PDF bytes -> markdown content + report. Raises
    :class:`ValidationError` instead of ever truncating silently."""
    if len(raw) > MAX_BYTES:
        raise ValidationError("Fichier PDF trop volumineux (maximum 20 Mio)")
    if not raw.startswith(b"%PDF"):
        raise ValidationError("Fichier PDF invalide (en-tête %PDF manquant)")

    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted:
            raise ValidationError("PDF protégé par mot de passe non pris en charge")
        pages = reader.pages
        num_pages = len(pages)
    except ValidationError:
        raise
    except (PdfReadError, ValueError, KeyError) as exc:
        raise ValidationError("Fichier PDF invalide ou corrompu") from exc

    if num_pages > MAX_PAGES:
        raise ValidationError(f"PDF trop long ({num_pages} pages, maximum 300)")

    all_lines: list[list[tuple[str, float]]] = []
    total_chars = 0
    for page in pages:
        lines = _page_lines(page)
        all_lines.append(lines)
        total_chars += sum(len(text) for text, _ in lines)
        if total_chars > MAX_CONTENT_CHARS:
            raise ValidationError(
                "PDF converti trop volumineux pour un pad (1,9 M caractères maximum)"
            )

    size_weight: dict[int, int] = {}
    for lines in all_lines:
        for text, size in lines:
            key = round(size)
            size_weight[key] = size_weight.get(key, 0) + len(text)
    body_size = max(size_weight, key=size_weight.get) if size_weight else 0.0

    ctx: dict[str, Any] = {
        "warnings": [],
        "images_seen": 0,
        "images_embedded": 0,
        "links_mapped": 0,
        "links_unmapped": 0,
    }
    headings = 0
    blocks: list[str] = []
    paragraph_buf: list[str] = []

    def flush_paragraph() -> None:
        if paragraph_buf:
            blocks.append(" ".join(paragraph_buf))
            paragraph_buf.clear()

    for index, page in enumerate(pages):
        for text, size in all_lines[index]:
            escaped = _escape_md(text)
            level = _heading_level(size, body_size)
            if level:
                flush_paragraph()
                headings += 1
                blocks.append(f"{'#' * level} {escaped}")
            else:
                paragraph_buf.append(escaped)
        flush_paragraph()
        blocks.extend(_render_images(page, ctx, index + 1))
        blocks.extend(_render_links(page, ctx, index + 1))

    ctx["warnings"].append(
        "Tableaux : non pris en charge pour les PDF (texte brut conservé, non mappé)"
    )
    if ctx["links_unmapped"]:
        ctx["warnings"].append(
            f"{ctx['links_unmapped']} lien(s) interne(s) ou non pris en charge "
            "n'ont pas été convertis (navigation non mappée)"
        )

    content = "\n\n".join(b for b in blocks if b).strip()
    title = (reader.metadata.title or "").strip()[:100] if reader.metadata else ""
    images_unmapped = ctx["images_seen"] - ctx["images_embedded"]
    return {
        "title": title or None,
        "content": content,
        "warnings": ctx["warnings"],
        "stats": {
            "pages": num_pages,
            "headings": headings,
            "tables": 0,
            "images_mapped": ctx["images_embedded"],
            "images_unmapped": images_unmapped,
            "links_mapped": ctx["links_mapped"],
            "links_unmapped": ctx["links_unmapped"],
        },
    }


async def import_pdf(
    session: Any,
    owner: UUID,
    workspace_id: Optional[UUID],
    raw: bytes,
    filename: Optional[str],
    dry_run: bool,
) -> dict[str, Any]:
    # pypdf parsing/image decoding is CPU-bound: never on the event loop.
    converted = await asyncio.to_thread(convert_pdf, raw)
    title = converted["title"] or (filename or "").rsplit(".", 1)[0].strip() or "Document importé"
    title = " ".join(title.split())[:100] or "Document importé"
    warnings = list(converted["warnings"])
    if not converted["content"].strip():
        warnings.append("Document vide une fois converti (pad créé sans contenu)")

    report: dict[str, Any] = {
        "dry_run": dry_run,
        "title": title,
        "preview": converted["content"][:400],
        "warnings": warnings,
        "stats": converted["stats"],
    }
    if dry_run:
        report["status"] = "would_create"
        return report

    idempotency_key = "pdf-import-" + request_hash(
        [str(workspace_id), hashlib.sha256(raw).hexdigest()]
    )
    service = PadWriteService(session)
    try:
        pad, replay = await service.create_pad(
            Principal(id=owner),
            workspace_id=workspace_id,
            pad_type="document",
            display_name=title,
            content=converted["content"],
            source_type="pdf-import",
            idempotency_key=idempotency_key,
        )
    except ConflictError:
        await session.rollback()
        report["status"] = "duplicate"
        return report
    report["status"] = "duplicate" if replay else "created"
    report["id"] = pad["id"]
    return report
