"""Shared zip-bomb guard for zip-container imports (DOCX, Confluence
HTML export) (#468).

Entry count and uncompressed size are read from the central directory
-- no entry is inflated to decide -- and a path-depth/traversal check
rejects entries invisible to those directory-only checks. Mirrors the
bounds already reviewed for DOCX extraction in
``services/attachment_search.py`` (#466).
"""

from __future__ import annotations

import zipfile

from application.errors import ValidationError

MAX_ENTRIES = 500
MAX_UNCOMPRESSED_BYTES = 32 * 1024 * 1024
MAX_RATIO = 100
MAX_DEPTH = 15


def check_zip(
    archive: zipfile.ZipFile,
    raw_len: int,
    *,
    label: str = "Archive",
    max_entries: int = MAX_ENTRIES,
    max_uncompressed: int = MAX_UNCOMPRESSED_BYTES,
    max_ratio: int = MAX_RATIO,
    max_depth: int = MAX_DEPTH,
) -> int:
    """Validate entry count, paths and uncompressed size. Returns the
    total uncompressed size. Raises :class:`ValidationError` (never
    truncates or silently drops entries)."""
    infos = archive.infolist()
    if len(infos) > max_entries:
        raise ValidationError(f"{label} trop complexe ({len(infos)} entrées, maximum {max_entries})")
    uncompressed = 0
    for info in infos:
        name = info.filename.replace("\\", "/")
        segments = [s for s in name.split("/") if s]
        if name.startswith("/") or any(s == ".." for s in segments):
            raise ValidationError(f"{label} invalide (chemin suspect)")
        if len(segments) > max_depth:
            raise ValidationError(f"{label} trop profonde (maximum {max_depth} niveaux)")
        uncompressed += info.file_size
    if uncompressed > max_uncompressed:
        raise ValidationError(
            f"{label} trop volumineuse décompressée (maximum {max_uncompressed // (1024 * 1024)} Mio)"
        )
    if uncompressed > 10 * 1024 * 1024 and uncompressed / max(1, raw_len) > max_ratio:
        raise ValidationError(f"{label} suspecte (ratio de compression anormal)")
    return uncompressed
