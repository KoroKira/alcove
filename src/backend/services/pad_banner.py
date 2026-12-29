"""Card banners: closed motif/palette enums and upload re-encoding.

A banner is either absent (kind='auto': the client picks a
deterministic generated look from the pad id/title), a chosen
generated look (kind='generated', motif+palette from the enums below,
``seed_salt`` only to let 'shuffle' change a secondary visual variant
without changing motif/palette) or a custom image (kind='custom').
See ``database.models.pad_banner_model.PadBannerStore`` and
``routers/pad_router.py`` for the table and the endpoints.
"""
from __future__ import annotations

import hashlib
import io
from typing import Optional

# Closed enum (contract #5): any other value is a 422, never silently
# accepted. Keep in sync with the frontend's own copy of this list --
# it is the one surface where this list must match byte-for-byte.
MOTIFS: frozenset[str] = frozenset({
    "arcs", "points", "diagonales", "vagues", "cercles", "losanges",
    "rayures", "constellation",
})

# Short, matte palette names. Hex values are the reference the
# frontend reuses verbatim: two are the Alcove brand violets, the rest
# are muted neutrals/accents chosen to stay legible under the light
# text a banner motif is drawn with, none saturated or bright.
PALETTE_HEX: dict[str, str] = {
    "violet": "#534AB7",   # brand primary
    "lilas": "#AFA9EC",    # brand secondary
    "ardoise": "#4B5565",  # muted blue-grey
    "brume": "#C7CDD6",    # pale cool grey
    "sauge": "#7A9485",    # muted sage green
    "argile": "#B2704D",   # muted terracotta
    "encre": "#2E2A4A",    # dark muted indigo
    "poudre": "#D9A6A0",   # dusty rose
}
PALETTES: frozenset[str] = frozenset(PALETTE_HEX)


class BannerImageError(Exception):
    """Base for a rejected upload; ``status_code`` picks the HTTP response."""
    status_code = 422

    def __init__(self, detail: str, status_code: Optional[int] = None):
        super().__init__(detail)
        self.detail = detail
        if status_code is not None:
            self.status_code = status_code


class BannerImageUnsupported(BannerImageError):
    """Not a real PNG/JPEG/WEBP (wrong format, SVG, truncated, polyglot)."""
    status_code = 415


class BannerImageTooLarge(BannerImageError):
    """Dimensions/pixel count past the decompression-bomb bound."""
    status_code = 422


# Real banners never need more; this is also the decompression-bomb
# bound passed to Pillow, generous (~24x a 1200x400 banner) but far
# under bomb territory (a few hundred MB decoded at 4 bytes/px).
_MAX_DIMENSION = 6000
_MAX_PIXELS = 30_000_000

TARGET_WIDTH = 1200
TARGET_HEIGHT = 400
_MAX_OUTPUT_BYTES = 200 * 1024
_ALLOWED_FORMATS = {"PNG", "JPEG", "WEBP"}


def process_banner_upload(data: bytes) -> tuple[bytes, str, str]:
    """Validate, crop and re-encode an uploaded banner image.

    Returns ``(jpeg_bytes, mime, sha256_hex)``. The stored bytes are
    always our own re-encode of the decoded pixels -- never the
    original upload -- so a polyglot (valid image *plus* an embedded
    payload) or a format-spoofed file (SVG renamed .png, a lying
    Content-Type) cannot survive: Pillow must decode real pixel data
    of an allowed format, or this raises
    :class:`BannerImageUnsupported`/:class:`BannerImageTooLarge`
    instead of ever touching the input bytes again. EXIF is dropped by
    construction (re-encoding never copies it over).
    """
    from PIL import Image, UnidentifiedImageError

    # Deliberately not setting Image.MAX_IMAGE_PIXELS here: it is a
    # process-wide mutable default (Pillow's own global), and this
    # runs in the shared threadpool alongside services.pad_cover's
    # PDF-page rendering -- flipping it here would race that module's
    # own bound. The explicit width/height/pixel check right below,
    # plus the DecompressionBombError catch as a belt-and-suspenders,
    # is the actual anti-bomb guard and needs no global mutation.
    try:
        img = Image.open(io.BytesIO(data))
        fmt = (img.format or "").upper()
        if fmt not in _ALLOWED_FORMATS:
            raise BannerImageUnsupported(
                f"Unsupported image format: {fmt or 'unknown'}"
            )
        width, height = img.size
        if (
            width <= 0 or height <= 0
            or width > _MAX_DIMENSION or height > _MAX_DIMENSION
            or width * height > _MAX_PIXELS
        ):
            raise BannerImageTooLarge("Image dimensions out of bounds")
        img.load()
    except BannerImageError:
        raise
    except Image.DecompressionBombError:
        raise BannerImageTooLarge("Image dimensions out of bounds") from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise BannerImageUnsupported("Could not decode image") from exc

    if img.mode in ("RGBA", "LA", "P"):
        base = Image.new("RGB", img.size, (255, 255, 255))
        rgba = img.convert("RGBA")
        base.paste(rgba, mask=rgba.split()[-1])
        img = base
    else:
        img = img.convert("RGB")

    img = _crop_center(img, TARGET_WIDTH, TARGET_HEIGHT)
    encoded = _encode_bounded(img)
    digest = hashlib.sha256(encoded).hexdigest()
    return encoded, "image/jpeg", digest


def _crop_center(img, target_w: int, target_h: int):
    from PIL import Image

    src_w, src_h = img.size
    scale = max(target_w / src_w, target_h / src_h)
    new_w = max(target_w, round(src_w * scale))
    new_h = max(target_h, round(src_h * scale))
    img = img.resize((new_w, new_h), Image.LANCZOS)
    left = (new_w - target_w) // 2
    top = (new_h - target_h) // 2
    return img.crop((left, top, left + target_w, top + target_h))


def banner_payload(pad_id, row, can_edit: bool) -> dict:
    """The ``banners[pad_id]`` / mutation-response shape (contract #2/#3).

    ``row`` is a ``PadBannerStore`` (or any object exposing the same
    attributes) or ``None``. Only the fields that apply to the row's
    kind are included, so a stranger-safe response never ships a
    field with no meaning for it (e.g. ``url`` on a generated banner).
    """
    if row is None:
        return {"kind": "auto", "can_edit": can_edit}
    if row.mode == "custom":
        short = (row.image_hash or "")[:12]
        return {
            "kind": "custom",
            "url": f"/api/pad/{pad_id}/banner/image?v={short}",
            "can_edit": can_edit,
        }
    return {
        "kind": "generated",
        "motif": row.motif,
        "palette": row.palette,
        "seed_salt": row.seed_salt,
        "can_edit": can_edit,
    }


def _encode_bounded(img) -> bytes:
    """JPEG re-encode, quality stepped down in a bounded loop to fit
    ``_MAX_OUTPUT_BYTES`` (~200 KiB); never iterates unboundedly."""
    data = b""
    for quality in (85, 75, 65, 55, 45, 35, 25, 15):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        if len(data) <= _MAX_OUTPUT_BYTES:
            break
    return data
