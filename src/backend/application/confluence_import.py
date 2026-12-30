"""Confluence space export import: one pad per exported page, page-to-
page links resolved to Alcove wikilinks, headings/tables/images
mapped or explicitly flagged unmapped, dry-run report before any
write, idempotent per-page create (#468).

Scope: Confluence's "Export space to HTML" zip (per-page ``.html``
files plus an ``attachments``/``images`` tree) -- not the legacy full
site XML export (``entities.xml``), which is a different, much larger
format and is out of scope for this lot. A zip with no ``.html`` page
is rejected with a clear message rather than silently producing
nothing.

Parsed with the standard library only: ``html.parser`` builds a
minimal tree (no network, no new dependency) good enough to walk
headings/paragraphs/lists/tables/images/links -- the same posture as
``docx_import``, for the same reason: a flat-text converter cannot
report per-element mapped/unmapped.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import re
import zipfile
from html.parser import HTMLParser
from typing import Any, Optional
from urllib.parse import unquote
from uuid import UUID

from application.errors import ConflictError, ValidationError
from application.idempotency import request_hash
from application.pad_writes import PadWriteService
from application.principal import Principal
from application.zip_guard import check_zip

MAX_BYTES = 40 * 1024 * 1024
_ZIP_MAX_ENTRIES = 2000
_ZIP_MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024

MAX_PAGES = 300
MAX_HTML_BYTES_PER_PAGE = 5 * 1024 * 1024
MAX_HTML_NODES_PER_PAGE = 100_000
MAX_CONTENT_CHARS_PER_PAGE = 1_900_000
MAX_IMAGES_PER_PAGE = 40
MAX_IMAGE_BYTES = 2_000_000

IMAGE_EXT_MIME = {
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
    "gif": "image/gif", "bmp": "image/bmp", "webp": "image/webp",
}

_MD_ESCAPE_RE = re.compile(r"([\\`*_\[\]<>~])")
_WS_RE = re.compile(r"[ \t]+")

_VOID_TAGS = frozenset({
    "br", "img", "hr", "input", "meta", "link", "area", "base",
    "col", "embed", "source", "track", "wbr",
})
_ACTIVE_TAGS = frozenset({
    "script", "style", "iframe", "object", "embed", "form", "button",
    "select", "textarea", "svg", "canvas", "noscript", "template",
    "frame", "frameset", "applet",
})
_SILENT_SKIP_TAGS = frozenset({"head", "title", "meta", "link", "base"})
_BLOCK_TAGS = frozenset({
    "h1", "h2", "h3", "h4", "h5", "h6", "p", "ul", "ol", "blockquote",
    "pre", "hr", "table", "div", "section", "article", "aside",
    "header", "footer", "nav", "li", "figure", "figcaption",
})


def _escape_md(text: str) -> str:
    return _MD_ESCAPE_RE.sub(r"\\\1", text)


def _escape_url(url: str) -> str:
    return url.strip().replace(" ", "%20").replace("(", "%28").replace(")", "%29")


class _Node:
    __slots__ = ("tag", "attrs", "children")

    def __init__(self, tag: str, attrs: dict[str, str]):
        self.tag = tag
        self.attrs = attrs
        self.children: list[Any] = []


class _TreeBuilder(HTMLParser):
    def __init__(self, max_nodes: int):
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {})
        self.stack: list[_Node] = [self.root]
        self.node_count = 0
        self.max_nodes = max_nodes

    def _open(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> _Node:
        self.node_count += 1
        if self.node_count > self.max_nodes:
            raise ValidationError("Page HTML trop complexe (plus de 100 000 éléments)")
        node = _Node(tag, {k: (v or "") for k, v in attrs})
        self.stack[-1].children.append(node)
        return node

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        node = self._open(tag, attrs)
        if tag not in _VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        self._open(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data: str) -> None:
        if data:
            self.stack[-1].children.append(data)


def parse_html(html: str, max_nodes: int) -> _Node:
    builder = _TreeBuilder(max_nodes)
    builder.feed(html)
    return builder.root


def _find_first(node: _Node, tag: str) -> Optional[_Node]:
    for child in node.children:
        if isinstance(child, _Node):
            if child.tag == tag:
                return child
            found = _find_first(child, tag)
            if found is not None:
                return found
    return None


def _text_of(node: Optional[_Node]) -> str:
    if node is None:
        return ""
    parts: list[str] = []

    def walk(n: Any) -> None:
        if isinstance(n, str):
            parts.append(n)
        elif n.tag not in ("script", "style"):
            for c in n.children:
                walk(c)

    walk(node)
    return "".join(parts)


def _page_title(root: _Node, path: str) -> str:
    for tag in ("title", "h1"):
        el = _find_first(root, tag)
        if el is not None:
            text = " ".join(_text_of(el).split())
            if text:
                return text[:100]
    stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return stem[:100] or "Page importée"


def _classify_href(href: str) -> tuple[str, str]:
    href = href.strip()
    if not href:
        return "empty", ""
    if href.startswith("#"):
        return "anchor", href
    if href.startswith("//"):
        return "external", "https:" + href
    compact = re.sub(r"[\x00-\x20\x7f]", "", href)
    scheme = re.match(r"^([a-z][a-z0-9+.\-]*):", compact, re.IGNORECASE)
    if scheme:
        name = scheme.group(1).lower()
        if name in ("http", "https", "mailto"):
            return "external", href
        if name == "data" and re.match(
            r"^data:image/(png|jpeg|gif|webp|bmp);base64,", compact, re.IGNORECASE
        ):
            return "data-image", compact
        return "unsafe", name
    return "relative", href


def _normalize_join(base_dir: str, href: str) -> str:
    parts: list[str] = [] if href.startswith("/") else [s for s in base_dir.split("/") if s]
    for segment in href.lstrip("/").split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            if parts:
                parts.pop()
            continue
        parts.append(segment)
    return "/".join(parts)


def _resolve_asset(current_path: str, href: str, assets: dict[str, Any]) -> Optional[tuple[str, Any]]:
    base_dir = current_path.rsplit("/", 1)[0] if "/" in current_path else ""
    for candidate in (_normalize_join(base_dir, href), _normalize_join("", href)):
        info = assets.get(candidate.lower())
        if info is not None:
            return candidate, info
    return None


def _resolve_page_title(current_path: str, href: str, titles: dict[str, str]) -> Optional[str]:
    base_dir = current_path.rsplit("/", 1)[0] if "/" in current_path else ""
    candidates = [
        _normalize_join(base_dir, href).lower(),
        _normalize_join("", href).lower(),
        href.rsplit("/", 1)[-1].lower(),
    ]
    for candidate in candidates:
        title = titles.get(candidate)
        if title:
            return title
    return None


def _embed_image_bytes(path: str, info: Any, mime: str, ctx: dict[str, Any]) -> Optional[str]:
    if info.file_size > MAX_IMAGE_BYTES:
        ctx["warnings"].append(
            f"Image trop volumineuse ignorée : {path} "
            f"({info.file_size / 1_000_000:.1f} Mo, maximum {MAX_IMAGE_BYTES / 1_000_000:.1f} Mo)"
        )
        return None
    data = ctx["archive"].read(path)
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _render_image(img: _Node, ctx: dict[str, Any]) -> str:
    alt = _escape_md((img.attrs.get("alt") or "").strip())
    src = (img.attrs.get("src") or "").strip()
    if not src:
        return alt
    kind, value = _classify_href(src)
    if kind == "external":
        return f"![{alt}]({_escape_url(value)})"
    if kind == "data-image":
        if len(value) > MAX_CONTENT_CHARS_PER_PAGE:
            ctx["warnings"].append("Image intégrée trop volumineuse ignorée (texte alternatif conservé)")
            return alt
        return f"![{alt}]({value})"
    if kind in ("unsafe", "anchor", "empty"):
        ctx["warnings"].append(f"Image ignorée (source non prise en charge) : {src}")
        return alt
    ctx["images_seen"] += 1
    if ctx["images_embedded"] >= MAX_IMAGES_PER_PAGE:
        ctx["warnings"].append(
            f"Image non intégrée (maximum {MAX_IMAGES_PER_PAGE} images par page) : {src}"
        )
        return alt
    decoded = unquote(value.split("#")[0])
    resolved = _resolve_asset(ctx["path"], decoded, ctx["assets"])
    if resolved is None:
        ctx["warnings"].append(f"Image non intégrée (introuvable dans l'archive) : {src}")
        return alt
    path, info = resolved
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    mime = IMAGE_EXT_MIME.get(ext)
    if not mime:
        ctx["warnings"].append(f"Image non intégrée (format non pris en charge) : {src}")
        return alt
    data_uri = _embed_image_bytes(path, info, mime, ctx)
    if data_uri is None:
        return alt
    ctx["images_embedded"] += 1
    return f"![{alt}]({data_uri})"


def _render_link(a: _Node, ctx: dict[str, Any]) -> str:
    href = (a.attrs.get("href") or "").strip()
    label = _inline_children(a, ctx).strip()
    if not href:
        return label
    decoded = unquote(href)
    kind, value = _classify_href(decoded)
    if kind == "external":
        ctx["links_mapped"] += 1
        return f"[{label or value}]({_escape_url(value)})"
    if kind == "anchor":
        ctx["links_unmapped"] += 1
        ctx["warnings"].append(f"Ancre de page non prise en charge, texte conservé : {label or href}")
        return label
    if kind in ("unsafe", "data-image", "empty"):
        ctx["links_unmapped"] += 1
        ctx["warnings"].append(f"Lien non pris en charge, texte conservé : {label or href}")
        return label

    path_only = value.split("#")[0]
    if path_only.lower().endswith((".html", ".htm")):
        target_title = _resolve_page_title(ctx["path"], path_only, ctx["titles"])
        if target_title:
            ctx["links_mapped"] += 1
            if label and label != target_title:
                return f"[[{target_title}|{label.replace('|', '/')}]]"
            return f"[[{target_title}]]"
        ctx["links_unmapped"] += 1
        ctx["warnings"].append(
            f"Page liée introuvable dans l'export, texte conservé : {label or path_only}"
        )
        return label

    resolved = _resolve_asset(ctx["path"], path_only, ctx["assets"])
    if resolved is not None:
        path, info = resolved
        ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
        mime = IMAGE_EXT_MIME.get(ext)
        if mime:
            data_uri = _embed_image_bytes(path, info, mime, ctx)
            if data_uri is not None:
                ctx["links_mapped"] += 1
                return f"[{label or path.rsplit('/', 1)[-1]}]({data_uri})"
    ctx["links_unmapped"] += 1
    ctx["warnings"].append(
        f"Pièce jointe non intégrée, texte conservé : {label or path_only}"
    )
    return label


def _render_inline(node: Any, ctx: dict[str, Any]) -> str:
    if isinstance(node, str):
        return _escape_md(node)
    tag = node.tag
    if tag in _ACTIVE_TAGS:
        ctx["warnings"].append(f"Contenu actif ou non pris en charge ignoré : <{tag}>")
        return ""
    if tag in _SILENT_SKIP_TAGS:
        return ""
    if tag == "br":
        return "  \n"
    if tag == "img":
        return _render_image(node, ctx)
    if tag == "a":
        return _render_link(node, ctx)
    if tag in ("strong", "b"):
        inner = _inline_children(node, ctx).strip()
        return f"**{inner}**" if inner else ""
    if tag in ("em", "i"):
        inner = _inline_children(node, ctx).strip()
        return f"*{inner}*" if inner else ""
    if tag in ("s", "del", "strike"):
        inner = _inline_children(node, ctx).strip()
        return f"~~{inner}~~" if inner else ""
    if tag == "code":
        raw = _text_of(node).replace("\n", " ")
        if not raw.strip():
            return ""
        fence = "``" if "`" in raw else "`"
        return f"{fence}{raw}{fence}"
    return _inline_children(node, ctx)


def _inline_children(node: _Node, ctx: dict[str, Any]) -> str:
    return "".join(_render_inline(c, ctx) for c in node.children)


def _heading_text(el: _Node, ctx: dict[str, Any]) -> str:
    return _WS_RE.sub(" ", _inline_children(el, ctx)).strip()


def _list_markdown(list_el: _Node, ctx: dict[str, Any], depth: int) -> str:
    ordered = list_el.tag == "ol"
    lines: list[str] = []
    index = 0
    for item in list_el.children:
        if isinstance(item, str) or item.tag != "li":
            continue
        nested = [c for c in item.children if isinstance(c, _Node) and c.tag in ("ul", "ol")]
        own = [c for c in item.children if not (isinstance(c, _Node) and c.tag in ("ul", "ol"))]
        text = _WS_RE.sub(" ", "".join(_render_inline(n, ctx) for n in own)).strip()
        marker = f"{index + 1}." if ordered else "-"
        lines.append(f"{'  ' * depth}{marker} {text}".rstrip())
        for sub in nested:
            lines.append(_list_markdown(sub, ctx, depth + 1))
        index += 1
    return "\n".join(lines)


def _table_rows(table: _Node) -> list[_Node]:
    rows: list[_Node] = []
    for child in table.children:
        if isinstance(child, str):
            continue
        if child.tag == "tr":
            rows.append(child)
        elif child.tag in ("thead", "tbody", "tfoot"):
            rows.extend(c for c in child.children if isinstance(c, _Node) and c.tag == "tr")
    return rows


def _table_markdown(table: _Node, ctx: dict[str, Any]) -> tuple[Optional[str], bool]:
    rows = _table_rows(table)
    merged = False
    grid: list[list[str]] = []
    for tr in rows:
        cells: list[str] = []
        for cell in tr.children:
            if isinstance(cell, str) or cell.tag not in ("td", "th"):
                continue
            if cell.attrs.get("colspan") or cell.attrs.get("rowspan"):
                merged = True
            text = _WS_RE.sub(" ", _inline_children(cell, ctx)).strip().replace("|", "\\|").replace("\n", " ")
            cells.append(text)
        if cells:
            grid.append(cells)
    if not grid:
        return None, merged
    width = max(len(row) for row in grid)

    def pad(row: list[str]) -> list[str]:
        return row + [""] * (width - len(row))

    lines = [
        "| " + " | ".join(pad(grid[0])) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]
    for row in grid[1:]:
        lines.append("| " + " | ".join(pad(row)) + " |")
    return "\n".join(lines), merged


def _block_element(el: _Node, ctx: dict[str, Any]) -> list[str]:
    tag = el.tag
    if re.match(r"^h[1-6]$", tag):
        text = _heading_text(el, ctx)
        if not text:
            return []
        ctx["headings"] += 1
        return [f"{'#' * int(tag[1])} {text}"]
    if tag == "p":
        text = _WS_RE.sub(" ", _inline_children(el, ctx)).strip()
        return [text] if text else []
    if tag == "hr":
        return ["---"]
    if tag in ("ul", "ol"):
        text = _list_markdown(el, ctx, 0)
        return [text] if text else []
    if tag == "pre":
        code = _find_first(el, "code")
        raw = (_text_of(code) if code else _text_of(el)).rstrip("\n")
        fence = "````" if "```" in raw else "```"
        return [f"{fence}\n{raw}\n{fence}"] if raw.strip() else []
    if tag == "blockquote":
        inner = _block_children(el, ctx)
        text = "\n\n".join(inner).strip()
        if not text:
            return []
        return ["\n".join(f"> {line}" if line else ">" for line in text.split("\n"))]
    if tag == "table":
        text, merged = _table_markdown(el, ctx)
        if merged:
            ctx["merged"] = True
        if text:
            ctx["tables"] += 1
        return [text] if text else []
    if tag == "li":
        text = _heading_text(el, ctx)
        return [f"- {text}"] if text else []
    if tag == "figcaption":
        text = _heading_text(el, ctx)
        return [f"*{text}*"] if text else []
    if tag in _ACTIVE_TAGS:
        ctx["warnings"].append(f"Contenu actif ou non pris en charge ignoré : <{tag}>")
        return []
    if tag in _SILENT_SKIP_TAGS:
        return []
    return _block_children(el, ctx)


def _block_children(node: _Node, ctx: dict[str, Any]) -> list[str]:
    blocks: list[str] = []
    inline_run: list[Any] = []

    def flush() -> None:
        if not inline_run:
            return
        text = _WS_RE.sub(" ", "".join(_render_inline(n, ctx) for n in inline_run)).strip()
        inline_run.clear()
        if text:
            blocks.append(text)

    for child in node.children:
        if isinstance(child, str):
            inline_run.append(child)
            continue
        if child.tag in _BLOCK_TAGS or child.tag in _ACTIVE_TAGS or child.tag in _SILENT_SKIP_TAGS:
            flush()
            blocks.extend(_block_element(child, ctx))
        else:
            inline_run.append(child)
    flush()
    return blocks


def _render_page(page: dict[str, Any], titles: dict[str, str], assets: dict[str, Any], archive: zipfile.ZipFile) -> tuple[str, dict[str, Any]]:
    ctx: dict[str, Any] = {
        "warnings": [], "headings": 0, "tables": 0, "merged": False,
        "links_mapped": 0, "links_unmapped": 0,
        "images_seen": 0, "images_embedded": 0,
        "path": page["path"], "titles": titles, "assets": assets, "archive": archive,
    }
    body = _find_first(page["root"], "body") or page["root"]
    blocks = _block_children(body, ctx)
    content = "\n\n".join(b for b in blocks if b).strip()
    if len(content) > MAX_CONTENT_CHARS_PER_PAGE:
        raise ValidationError(
            f"Page convertie trop volumineuse pour un pad : {page['path']} "
            "(1,9 M caractères maximum)"
        )
    if not content:
        ctx["warnings"].append("Page vide une fois convertie (pad créé sans contenu)")
    return content, ctx


def parse_confluence_zip(raw: bytes) -> dict[str, Any]:
    """Pure conversion: zip bytes -> per-page markdown + report. Raises
    :class:`ValidationError` instead of ever truncating silently."""
    if len(raw) > MAX_BYTES:
        raise ValidationError("Archive Confluence trop volumineuse (maximum 40 Mio)")
    if not raw.startswith(b"PK\x03\x04"):
        raise ValidationError("Archive Confluence invalide (pas une archive ZIP)")
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ValidationError("Archive Confluence invalide ou corrompue") from exc

    with archive:
        check_zip(
            archive, len(raw), label="Archive Confluence",
            max_entries=_ZIP_MAX_ENTRIES, max_uncompressed=_ZIP_MAX_UNCOMPRESSED_BYTES,
        )
        infos = [i for i in archive.infolist() if not i.is_dir()]
        has_root_index = any(
            i.filename.replace("\\", "/").lower() == "index.html" for i in infos
        )
        page_infos = []
        assets: dict[str, Any] = {}
        for info in infos:
            name = info.filename.replace("\\", "/")
            lower = name.lower()
            if lower.endswith((".html", ".htm")):
                if lower == "index.html":
                    continue
                page_infos.append(info)
            else:
                assets[lower] = info

        if not page_infos:
            raise ValidationError("Archive Confluence : aucune page HTML trouvée")
        if len(page_infos) > MAX_PAGES:
            raise ValidationError(
                f"Archive Confluence trop grande ({len(page_infos)} pages, maximum 300)"
            )

        parsed = []
        for info in page_infos:
            path = info.filename.replace("\\", "/")
            if info.file_size > MAX_HTML_BYTES_PER_PAGE:
                raise ValidationError(f"Page HTML trop volumineuse : {path} (maximum 5 Mio)")
            raw_html = archive.read(path).decode("utf-8", errors="replace")
            root = parse_html(raw_html, MAX_HTML_NODES_PER_PAGE)
            title = _page_title(root, path)
            parsed.append({"path": path, "root": root, "title": title, "raw": raw_html})

        titles: dict[str, str] = {}
        for page in parsed:
            titles[page["path"].lower()] = page["title"]
            titles.setdefault(page["path"].rsplit("/", 1)[-1].lower(), page["title"])

        pages_out = []
        merged_pages = 0
        for page in parsed:
            content, ctx = _render_page(page, titles, assets, archive)
            if ctx["merged"]:
                merged_pages += 1
            pages_out.append({
                "path": page["path"],
                "title": page["title"],
                "content": content,
                "raw": page["raw"],
                "warnings": ctx["warnings"],
                "stats": {
                    "headings": ctx["headings"],
                    "tables": ctx["tables"],
                    "images_mapped": ctx["images_embedded"],
                    "images_unmapped": ctx["images_seen"] - ctx["images_embedded"],
                    "links_mapped": ctx["links_mapped"],
                    "links_unmapped": ctx["links_unmapped"],
                },
            })

    global_warnings = []
    if merged_pages:
        global_warnings.append(
            f"Fusions de cellules non préservées dans {merged_pages} page(s) (converties sans fusion)"
        )
    skipped = []
    if has_root_index:
        skipped.append({
            "name": "index.html",
            "reason": "Sommaire Confluence ignoré (pas un contenu de page)",
        })
    return {"pages": pages_out, "skipped": skipped, "global_warnings": global_warnings}


async def import_confluence_zip(
    session: Any,
    owner: UUID,
    workspace_id: Optional[UUID],
    raw: bytes,
    dry_run: bool,
) -> dict[str, Any]:
    # HTML-tree parsing is CPU-bound: never run it on the event loop.
    parsed = await asyncio.to_thread(parse_confluence_zip, raw)
    service = PadWriteService(session)
    items: list[dict[str, Any]] = []
    for page in parsed["pages"]:
        title = " ".join(page["title"].split())[:100] or "Page importée"
        item: dict[str, Any] = {
            "name": title,
            "warnings": page["warnings"],
            "stats": page["stats"],
        }
        if dry_run:
            item["status"] = "would_create"
            items.append(item)
            continue
        idempotency_key = "confluence-import-" + request_hash([
            str(workspace_id),
            hashlib.sha256((page["path"] + "\0" + page["raw"]).encode("utf-8")).hexdigest(),
        ])
        try:
            pad, replay = await service.create_pad(
                Principal(id=owner),
                workspace_id=workspace_id,
                pad_type="document",
                display_name=title,
                content=page["content"],
                source_type="confluence-import",
                idempotency_key=idempotency_key,
            )
        except ConflictError:
            await session.rollback()
            item["status"] = "duplicate"
            items.append(item)
            continue
        item["status"] = "duplicate" if replay else "created"
        item["id"] = pad["id"]
        items.append(item)

    for skip in parsed["skipped"]:
        items.append({"name": skip["name"], "status": "skipped", "reason": skip["reason"]})

    return {"dry_run": dry_run, "items": items, "warnings": parsed["global_warnings"]}
