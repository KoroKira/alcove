"""Bounded EPUB spine reader. No filesystem, HTML renderer or network access."""
import io
import posixpath
import zipfile
from urllib.parse import unquote

from defusedxml.ElementTree import fromstring

MAX_SECTIONS = 100
MAX_XML = 2 * 1024 * 1024
MAX_EXPANDED = 16 * 1024 * 1024


def _path(name):
    if not name or name.startswith("/") or any(c in name for c in ("\\", ":", "\x00")) or ".." in name.split("/"):
        raise ValueError("Unsafe EPUB path")
    return posixpath.normpath(name)


def _tag(node):
    return node.tag.rsplit("}", 1)[-1].lower()


def read_epub(raw):
    from services.attachment_search import MAX_ATTACHMENT_BYTES, MAX_CHARS_PER_ATTACHMENT, ExtractedSection

    if len(raw) > MAX_ATTACHMENT_BYTES:
        return []
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if len(entries) > 500 or sum(e.file_size for e in entries) > MAX_EXPANDED:
            return []
        names = set()
        for entry in entries:
            name = _path(entry.orig_filename)
            if (name in names or entry.flag_bits & 1 or entry.file_size > 100 * max(1, entry.compress_size)
                    or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                return []
            names.add(name)

        visited = set()

        def xml(path):
            if path in visited or archive.getinfo(path).file_size > MAX_XML:
                raise ValueError("Repeated or oversized XML")
            visited.add(path)
            # EPUB 3 often includes the harmless HTML5 doctype.
            return fromstring(archive.read(path), forbid_entities=True, forbid_external=True)

        container = xml("META-INF/container.xml")
        opf = _path(next(n.attrib["full-path"] for n in container.iter() if _tag(n) == "rootfile"))
        package = xml(opf)
        manifest = {n.get("id"): n.get("href") for n in package.iter()
                    if _tag(n) == "item" and n.get("media-type") == "application/xhtml+xml"}
        sections = []
        remaining = MAX_CHARS_PER_ATTACHMENT
        spine = (n for n in package.iter() if _tag(n) == "itemref")
        for order, ref in enumerate(spine, 1):
            if order > MAX_SECTIONS or not remaining:
                break
            href = manifest.get(ref.get("idref"))
            if not href:
                continue
            path = _path(unquote(href.split("#")[0]))
            chapter = xml(posixpath.join(posixpath.dirname(opf), path))
            body = next(n for n in chapter.iter() if _tag(n) == "body")
            for node in body.iter():
                if _tag(node) in {"p", "br", "li", "h1", "h2", "h3"}:
                    node.tail = "\n" + (node.tail or "")
                if _tag(node) in {"script", "style", "iframe", "object", "svg", "template"}:
                    tail = node.tail
                    node.clear()
                    node.tail = tail
            heading = next((n for n in body.iter() if _tag(n) in {"h1", "h2", "h3"}), None)
            title = " ".join("".join(heading.itertext()).split())[:200] if heading is not None else ""
            text = "\n".join(" ".join(line.split()) for line in " ".join(body.itertext()).splitlines() if line.strip())[:remaining]
            if text:
                sections.append(ExtractedSection(None, f"{order} · {title}" if title else str(order), text))
                remaining -= len(text)
        return sections
