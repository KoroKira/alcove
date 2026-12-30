"""Structured DOCX import: headings, tables, images and links mapped
or explicitly flagged, dry-run report before any write, idempotent
create (#468).

Parsed with the standard library only (zipfile + ElementTree), no
network access and no new dependency: a DOCX is a zip of OOXML parts,
walked directly rather than through a black-box converter, so every
heading/table/image/link can be counted and reported as mapped or
not -- a flat-text converter (markitdown, used by the unrelated
``/api/ingest/file`` AI pipeline) cannot give that guarantee.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from typing import Any, Optional
from uuid import UUID

from application.errors import ConflictError, ValidationError
from application.idempotency import request_hash
from application.pad_writes import PadWriteService
from application.principal import Principal
from application.zip_guard import check_zip

MAX_BYTES = 20 * 1024 * 1024

# Zip-bomb guard constants kept here for test monkeypatching / messages
# that mention DOCX specifically; the check itself is shared (#468).
_ZIP_MAX_ENTRIES = 500
_ZIP_MAX_UNCOMPRESSED_BYTES = 32 * 1024 * 1024
_ZIP_MAX_RATIO = 100
_ZIP_MAX_DEPTH = 15

MAX_PARAGRAPHS = 20_000
MAX_CONTENT_CHARS = 1_900_000
MAX_IMAGES = 40
MAX_IMAGE_BYTES = 2_000_000

_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_R_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_A_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_RELS_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_DC_NS = "{http://purl.org/dc/elements/1.1/}"

_HEADING_STYLE_RE = re.compile(r"^(?:heading|titre)\s*([1-6])$", re.IGNORECASE)
_SAFE_SCHEME_RE = re.compile(r"^(https?|mailto):", re.IGNORECASE)
_MD_ESCAPE_RE = re.compile(r"([\\`*_\[\]<>~])")

IMAGE_EXT_MIME = {
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
    "gif": "image/gif", "bmp": "image/bmp",
}


def _escape_md(text: str) -> str:
    return _MD_ESCAPE_RE.sub(r"\\\1", text)


def _escape_url(url: str) -> str:
    return url.strip().replace(" ", "%20").replace("(", "%28").replace(")", "%29")


def _check_zip(archive: zipfile.ZipFile, raw_len: int) -> None:
    check_zip(
        archive, raw_len, label="Archive DOCX",
        max_entries=_ZIP_MAX_ENTRIES, max_uncompressed=_ZIP_MAX_UNCOMPRESSED_BYTES,
        max_ratio=_ZIP_MAX_RATIO, max_depth=_ZIP_MAX_DEPTH,
    )


def _parse_rels(archive: zipfile.ZipFile) -> dict[str, dict[str, str]]:
    try:
        raw = archive.read("word/_rels/document.xml.rels")
    except KeyError:
        return {}
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return {}
    rels: dict[str, dict[str, str]] = {}
    for rel in root.iter(f"{_RELS_NS}Relationship"):
        rid = rel.get("Id")
        if rid:
            rels[rid] = {
                "target": rel.get("Target") or "",
                "mode": rel.get("TargetMode") or "Internal",
            }
    return rels


def _parse_title(archive: zipfile.ZipFile) -> Optional[str]:
    try:
        raw = archive.read("docProps/core.xml")
    except KeyError:
        return None
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return None
    el = root.find(f"{_DC_NS}title")
    if el is not None and el.text and el.text.strip():
        return " ".join(el.text.split())[:100]
    return None


def _resolve_part_path(base_part: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    base_dir = base_part.rsplit("/", 1)[0] if "/" in base_part else ""
    parts = [s for s in base_dir.split("/") if s]
    for segment in target.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            if parts:
                parts.pop()
            continue
        parts.append(segment)
    return "/".join(parts)


def _render_drawing(drawing: ET.Element, ctx: dict[str, Any]) -> Optional[str]:
    blip = drawing.find(f".//{_A_NS}blip")
    if blip is None:
        return None
    rid = blip.get(f"{_R_NS}embed")
    if not rid:
        return None
    rel = ctx["rels"].get(rid)
    if not rel or not rel.get("target"):
        ctx["warnings"].append("Image non intégrée (relation introuvable dans le document)")
        ctx["images_seen"] += 1
        return None
    path = _resolve_part_path("word/document.xml", rel["target"])
    ctx["images_seen"] += 1
    if ctx["images_embedded"] >= MAX_IMAGES:
        ctx["warnings"].append(
            f"Image non intégrée (maximum {MAX_IMAGES} images par import) : {path}"
        )
        return None
    info = ctx["media"].get(path)
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    mime = IMAGE_EXT_MIME.get(ext)
    if info is None or not mime:
        ctx["warnings"].append(f"Image non intégrée (format non pris en charge) : {path}")
        return None
    if info.file_size > MAX_IMAGE_BYTES:
        ctx["warnings"].append(
            f"Image trop volumineuse ignorée : {path} "
            f"({info.file_size / 1_000_000:.1f} Mo, maximum {MAX_IMAGE_BYTES / 1_000_000:.1f} Mo)"
        )
        return None
    data = ctx["archive"].read(path)
    b64 = base64.b64encode(data).decode("ascii")
    ctx["images_embedded"] += 1
    return f"![]({'data:' + mime + ';base64,' + b64})"


def _toggle(rpr: Optional[ET.Element], tag: str) -> bool:
    if rpr is None:
        return False
    el = rpr.find(f"{_W_NS}{tag}")
    if el is None:
        return False
    val = (el.get(f"{_W_NS}val") or "").strip().lower()
    return val not in ("0", "false", "none")


def _render_run(run: ET.Element, ctx: dict[str, Any]) -> str:
    texts: list[str] = []
    images: list[str] = []
    for node in run:
        if node.tag == f"{_W_NS}t":
            texts.append(node.text or "")
        elif node.tag == f"{_W_NS}tab":
            texts.append(" ")
        elif node.tag in (f"{_W_NS}br", f"{_W_NS}cr"):
            texts.append("\n")
        elif node.tag == f"{_W_NS}drawing":
            rendered = _render_drawing(node, ctx)
            if rendered:
                images.append(rendered)
    text = _escape_md("".join(texts))
    if text.strip():
        rpr = run.find(f"{_W_NS}rPr")
        if _toggle(rpr, "b"):
            text = f"**{text}**"
        if _toggle(rpr, "i"):
            text = f"*{text}*"
        if _toggle(rpr, "strike"):
            text = f"~~{text}~~"
    return text + "".join(images)


def _render_hyperlink(hyperlink: ET.Element, ctx: dict[str, Any]) -> str:
    label = "".join(
        _render_run(child, ctx) for child in hyperlink if child.tag == f"{_W_NS}r"
    ).strip()
    rid = hyperlink.get(f"{_R_NS}id")
    anchor = hyperlink.get(f"{_W_NS}anchor")
    if rid:
        rel = ctx["rels"].get(rid)
        target = (rel or {}).get("target", "")
        if rel and rel.get("mode") == "External" and _SAFE_SCHEME_RE.match(target.strip()):
            ctx["links_mapped"] += 1
            return f"[{label or target}]({_escape_url(target)})"
        ctx["links_unmapped"] += 1
        ctx["warnings"].append(
            f"Lien non pris en charge, texte conservé : {label or target or rid}"
        )
        return label
    if anchor:
        ctx["links_unmapped"] += 1
        ctx["warnings"].append(
            f"Lien interne vers un signet non pris en charge : {label or anchor} (texte conservé)"
        )
        return label
    return label


def _paragraph_inline(paragraph: ET.Element, ctx: dict[str, Any]) -> tuple[str, bool]:
    segments: list[str] = []
    is_list = paragraph.find(f"{_W_NS}pPr/{_W_NS}numPr") is not None
    for child in paragraph:
        if child.tag == f"{_W_NS}r":
            segments.append(_render_run(child, ctx))
        elif child.tag == f"{_W_NS}hyperlink":
            segments.append(_render_hyperlink(child, ctx))
        elif child.tag == f"{_W_NS}ins":
            for sub in child:
                if sub.tag == f"{_W_NS}r":
                    segments.append(_render_run(sub, ctx))
                elif sub.tag == f"{_W_NS}hyperlink":
                    segments.append(_render_hyperlink(sub, ctx))
        # w:del (tracked deletions) is intentionally skipped: removed
        # text must never reappear in the imported pad.
    return "".join(segments), is_list


def _heading_level(paragraph: ET.Element) -> Optional[int]:
    style_el = paragraph.find(f"{_W_NS}pPr/{_W_NS}pStyle")
    if style_el is None:
        return None
    val = (style_el.get(f"{_W_NS}val") or "").strip()
    match = _HEADING_STYLE_RE.match(val)
    return int(match.group(1)) if match else None


def _render_body_paragraph(paragraph: ET.Element, ctx: dict[str, Any]) -> Optional[str]:
    text, is_list = _paragraph_inline(paragraph, ctx)
    stripped = text.strip()
    if not stripped:
        return None
    level = _heading_level(paragraph)
    if level:
        ctx["headings"] += 1
        return f"{'#' * level} {stripped}"
    if is_list:
        return "\n".join(f"- {line}" for line in stripped.split("\n") if line.strip())
    return stripped


def _render_table(tbl: ET.Element, ctx: dict[str, Any]) -> tuple[Optional[str], bool]:
    rows: list[list[str]] = []
    merged = False
    for tr in tbl.findall(f"{_W_NS}tr"):
        cells: list[str] = []
        for tc in tr.findall(f"{_W_NS}tc"):
            tc_pr = tc.find(f"{_W_NS}tcPr")
            if tc_pr is not None and (
                tc_pr.find(f"{_W_NS}gridSpan") is not None
                or tc_pr.find(f"{_W_NS}vMerge") is not None
            ):
                merged = True
            lines = []
            for p in tc.findall(f"{_W_NS}p"):
                text, _ = _paragraph_inline(p, ctx)
                if text.strip():
                    lines.append(text.strip())
            cells.append("<br>".join(lines).replace("|", "\\|"))
        if cells:
            rows.append(cells)
    if not rows:
        return None, merged
    ctx["tables"] += 1
    width = max(len(row) for row in rows)

    def pad(row: list[str]) -> list[str]:
        return row + [""] * (width - len(row))

    lines = [
        "| " + " | ".join(pad(rows[0])) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]
    for row in rows[1:]:
        lines.append("| " + " | ".join(pad(row)) + " |")
    return "\n".join(lines), merged


def convert_docx(raw: bytes) -> dict[str, Any]:
    """Pure conversion: DOCX bytes -> markdown content + report. Raises
    :class:`ValidationError` instead of ever truncating silently."""
    if len(raw) > MAX_BYTES:
        raise ValidationError("Fichier DOCX trop volumineux (maximum 20 Mio)")
    if not raw.startswith(b"PK\x03\x04"):
        raise ValidationError("Fichier DOCX invalide (pas une archive ZIP)")
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ValidationError("Fichier DOCX invalide ou corrompu") from exc

    with archive:
        _check_zip(archive, len(raw))
        try:
            document_xml = archive.read("word/document.xml")
        except KeyError as exc:
            raise ValidationError("DOCX invalide : word/document.xml absent") from exc
        if len(document_xml) > _ZIP_MAX_UNCOMPRESSED_BYTES:
            raise ValidationError("document.xml trop volumineux")
        try:
            root = ET.fromstring(document_xml)
        except ET.ParseError as exc:
            raise ValidationError("document.xml illisible (XML invalide)") from exc

        body = root.find(f"{_W_NS}body")
        if body is None:
            raise ValidationError("DOCX invalide : corps de document absent")

        ctx: dict[str, Any] = {
            "rels": _parse_rels(archive),
            "archive": archive,
            "media": {
                info.filename.replace("\\", "/"): info
                for info in archive.infolist()
                if info.filename.replace("\\", "/").startswith("word/media/")
            },
            "warnings": [],
            "headings": 0,
            "tables": 0,
            "merged_tables": 0,
            "links_mapped": 0,
            "links_unmapped": 0,
            "images_seen": 0,
            "images_embedded": 0,
        }
        title = _parse_title(archive)

        blocks: list[str] = []
        total_chars = 0
        paragraphs_seen = 0

        def push(block: Optional[str], merged: bool = False) -> None:
            nonlocal total_chars
            if merged:
                ctx["merged_tables"] += 1
            if not block:
                return
            total_chars_local = total_chars + len(block)
            if total_chars_local > MAX_CONTENT_CHARS:
                raise ValidationError(
                    "Document converti trop volumineux pour un pad (1,9 M caractères maximum)"
                )
            blocks.append(block)

        for child in body:
            if child.tag == f"{_W_NS}p":
                paragraphs_seen += 1
                if paragraphs_seen > MAX_PARAGRAPHS:
                    raise ValidationError("Document trop long (plus de 20 000 paragraphes)")
                push(_render_body_paragraph(child, ctx))
                total_chars = sum(len(b) for b in blocks)
            elif child.tag == f"{_W_NS}tbl":
                table_md, merged = _render_table(child, ctx)
                push(table_md, merged)
                total_chars = sum(len(b) for b in blocks)

        if ctx["merged_tables"]:
            ctx["warnings"].append(
                f"Fusions de cellules non préservées dans {ctx['merged_tables']} "
                "tableau(x) (converti sans fusion)"
            )

    content = "\n\n".join(blocks).strip()
    images_unmapped = ctx["images_seen"] - ctx["images_embedded"]
    return {
        "title": title,
        "content": content,
        "warnings": ctx["warnings"],
        "stats": {
            "headings": ctx["headings"],
            "tables": ctx["tables"],
            "images_mapped": ctx["images_embedded"],
            "images_unmapped": images_unmapped,
            "links_mapped": ctx["links_mapped"],
            "links_unmapped": ctx["links_unmapped"],
        },
    }


async def import_docx(
    session: Any,
    owner: UUID,
    workspace_id: Optional[UUID],
    raw: bytes,
    filename: Optional[str],
    dry_run: bool,
) -> dict[str, Any]:
    # XML/zip parsing is CPU-bound: never run it on the event loop.
    converted = await asyncio.to_thread(convert_docx, raw)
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

    idempotency_key = "docx-import-" + request_hash(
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
            source_type="docx-import",
            idempotency_key=idempotency_key,
        )
    except ConflictError:
        await session.rollback()
        report["status"] = "duplicate"
        return report
    report["status"] = "duplicate" if replay else "created"
    report["id"] = pad["id"]
    return report
