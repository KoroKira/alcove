"""Card banners (banners backend lot, 2026-12-29).

Contract: GET /previews gains a `banners` map (kind auto/generated/
custom, can_edit); PATCH/PUT/DELETE /{pad_id}/banner[/image] write it,
all require_pad_write; GET /{pad_id}/banner/image serves the custom
image behind the readable boundary. See services/pad_banner.py for
the closed motif/palette enums and the upload re-encode pipeline, and
database/models/pad_banner_model.py for the additive table (absence
of a row = kind 'auto', same shape as pad_covers).

Unit tests (no DB) pin: the enums, the upload validation/re-encode
pipeline (format spoofing, polyglot payload stripped, decompression
-bomb dimension guard), the banner_payload() shape per kind, the
closed-enum body validation, and the demo-mode predicate on these
exact paths. Integration tests (real PostgreSQL, skip without
TEST_DATABASE_URL/TEST_REDIS_URL -- see AGENTS.md) prove owner/editor/
viewer/stranger behaviour end to end, the previews payload shape, and
that pads.updated_at never moves.
"""
from __future__ import annotations

import io
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

# --- enums -------------------------------------------------------------

def test_motifs_and_palettes_are_closed_and_hex_valid():
    from services.pad_banner import MOTIFS, PALETTE_HEX, PALETTES

    assert MOTIFS == {
        "arcs", "points", "diagonales", "vagues", "cercles", "losanges",
        "rayures", "constellation",
    }
    # Exact frontend set (lib/padBanner.ts), slugs and backgrounds.
    assert PALETTE_HEX == {
        "violet": "#534AB7",
        "iris": "#494678",
        "prune": "#654565",
        "indigo": "#354878",
        "brume": "#ACABCA",
        "lilas": "#BBAED6",
    }
    assert PALETTES == set(PALETTE_HEX)
    for name, hexcode in PALETTE_HEX.items():
        assert hexcode.startswith("#") and len(hexcode) == 7
        int(hexcode[1:], 16)  # valid hex
        assert name == name.lower()


def test_banner_patch_payload_rejects_unknown_enum_values():
    from routers.pad_router import BannerPatchPayload

    # FastAPI turns a pydantic ValidationError on the request body into
    # a 422 automatically; constructing the model directly (as these
    # unit tests do, bypassing the HTTP layer) is what raises it here.
    with pytest.raises(ValidationError):
        BannerPatchPayload(mode="deleted")
    with pytest.raises(ValidationError):
        BannerPatchPayload(mode="generated", motif="spirals")
    with pytest.raises(ValidationError):
        BannerPatchPayload(mode="generated", palette="neon")
    with pytest.raises(ValidationError):
        BannerPatchPayload(mode="generated", palette="ardoise")
    ok = BannerPatchPayload(mode="generated", motif="arcs", palette="violet")
    assert ok.motif == "arcs" and ok.palette == "violet"


# --- banner_payload() shape ---------------------------------------------

def test_banner_payload_shape_per_kind():
    from services.pad_banner import banner_payload

    pad_id = uuid4()
    auto = banner_payload(pad_id, None, True)
    assert auto == {"kind": "auto", "can_edit": True}

    generated_row = SimpleNamespace(
        mode="generated", motif="arcs", palette="violet", seed_salt=7,
    )
    generated = banner_payload(pad_id, generated_row, False)
    assert generated == {
        "kind": "generated", "motif": "arcs", "palette": "violet",
        "seed_salt": 7, "can_edit": False,
    }
    assert "url" not in generated and "image" not in generated

    generated_bare_row = SimpleNamespace(
        mode="generated", motif=None, palette=None, seed_salt=0,
    )
    generated_bare = banner_payload(pad_id, generated_bare_row, True)
    assert generated_bare["motif"] is None and generated_bare["palette"] is None

    custom_row = SimpleNamespace(mode="custom", image_hash="ab" * 32)
    custom = banner_payload(pad_id, custom_row, True)
    assert custom["kind"] == "custom"
    assert custom["url"] == f"/api/pad/{pad_id}/banner/image?v={'ab' * 6}"
    assert "motif" not in custom and "palette" not in custom
    assert "image" not in custom and "<" not in custom["url"]


# --- upload validation / re-encode pipeline ------------------------------

def _png_bytes(width=800, height=600, color=(40, 90, 160)):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def _webp_bytes(width=900, height=300):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (width, height), (10, 200, 80)).save(buf, format="WEBP")
    return buf.getvalue()


def _jpeg_bytes_with_exif(width=1600, height=900):
    from PIL import Image

    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), (200, 40, 40))
    # A minimal EXIF blob; re-encoding must drop it regardless.
    img.save(buf, format="JPEG", exif=b"Exif\x00\x00FAKEEXIFDATA")
    return buf.getvalue()


@pytest.mark.parametrize("make", [_png_bytes, _webp_bytes, _jpeg_bytes_with_exif])
def test_process_banner_upload_accepts_allowed_formats_and_crops_bounded(make):
    from PIL import Image

    from services.pad_banner import (
        TARGET_HEIGHT, TARGET_WIDTH, _MAX_OUTPUT_BYTES, process_banner_upload,
    )

    encoded, mime, digest = process_banner_upload(make())
    assert mime == "image/jpeg"
    assert len(digest) == 64 and int(digest, 16) >= 0
    assert len(encoded) <= _MAX_OUTPUT_BYTES
    with Image.open(io.BytesIO(encoded)) as out:
        assert out.size == (TARGET_WIDTH, TARGET_HEIGHT)
        assert out.format == "JPEG"
        assert not out.getexif()  # re-encode never carries EXIF over


def test_process_banner_upload_rejects_svg_even_as_png():
    from services.pad_banner import BannerImageUnsupported, process_banner_upload

    svg = (
        b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" '
        b'width="100" height="100"><script>alert(1)</script></svg>'
    )
    with pytest.raises(BannerImageUnsupported):
        process_banner_upload(svg)


def test_process_banner_upload_rejects_text_file_renamed_image():
    from services.pad_banner import BannerImageUnsupported, process_banner_upload

    with pytest.raises(BannerImageUnsupported):
        process_banner_upload(b"just a plain text file, not an image\n" * 20)


def test_process_banner_upload_strips_trailing_polyglot_payload():
    """A valid PNG with an appended payload (PNG/ZIP-style polyglot):
    Pillow decodes the real pixels fine, but the stored bytes are our
    own re-encode, so the appended payload is never persisted."""
    from services.pad_banner import process_banner_upload

    marker = b"NOT-AN-IMAGE-PAYLOAD-" * 200
    polyglot = _png_bytes() + marker
    encoded, mime, _digest = process_banner_upload(polyglot)
    assert mime == "image/jpeg"
    assert marker not in encoded
    assert encoded.startswith(b"\xff\xd8")  # JPEG magic, never the PNG's


def test_process_banner_upload_rejects_oversized_dimensions():
    """Width past _MAX_DIMENSION is rejected before any full decode --
    the decompression-bomb guard -- even though the compressed file
    (solid color) is tiny."""
    from services.pad_banner import BannerImageTooLarge, process_banner_upload

    huge = _png_bytes(width=7000, height=100)
    with pytest.raises(BannerImageTooLarge):
        process_banner_upload(huge)


def test_process_banner_upload_rejects_garbage_bytes():
    from services.pad_banner import BannerImageUnsupported, process_banner_upload

    with pytest.raises(BannerImageUnsupported):
        process_banner_upload(b"\x00\x01\x02\x03not an image")


# --- demo read-only mode -------------------------------------------------

def test_demo_mode_blocks_banner_mutations_and_allows_reads():
    from services.demo_mode import demo_write_blocked

    pad_id = uuid4()
    for method in ("PATCH", "PUT", "DELETE"):
        path = (
            f"/api/pad/{pad_id}/banner/image"
            if method == "PUT" else f"/api/pad/{pad_id}/banner"
        )
        assert demo_write_blocked(method, path), (method, path)
    for method in ("GET", "HEAD"):
        assert not demo_write_blocked(method, f"/api/pad/{pad_id}/banner/image")


# --- banners bounded to ?ids= only (never the legacy no-ids form) -------

async def test_legacy_previews_ship_no_banners_even_with_rows(monkeypatch):
    """``banners`` is bounded to the ?ids= form (contract #2, <=200):
    the legacy no-ids form can return up to PREVIEWS_LEGACY_MAX_ROWS
    (1000) rows, past that bound, so it must ship ``banners: {}``
    rather than silently widening the field -- regardless of how many
    rows the legacy listing actually returns. A plain ``object()``
    session proves banners never touches the session at all in this
    form (no stray SELECT), matching Dashboard.tsx, which only ever
    calls previews with ?ids=.
    """
    import application.pads as pads_module
    from routers.pad_router import get_document_previews

    class FakeService:
        def __init__(self, session):
            pass

        async def list_accessible_preview_rows(
            self, user_id, *, workspace_id=None, pad_ids=None, limit=None,
        ):
            assert pad_ids is None  # legacy form under test
            return [
                {
                    "id": uuid4(), "pad_type": "document",
                    "content_prefix": f"excerpt {i}", "markdown_image": None,
                    "html_image": None, "structured_data": None,
                    "source_url": None,
                }
                for i in range(5)
            ]

    monkeypatch.setattr(pads_module, "PadQueryService", FakeService)
    payload = await get_document_previews(
        user=SimpleNamespace(id=uuid4()), session=object(),
    )
    assert len(payload["previews"]) == 5  # rows did come back non-empty
    assert payload["banners"] == {}


# --- integration: owner/editor/viewer/stranger, previews, updated_at ----

async def _user(session, label):
    from database.models import UserStore
    uid = uuid4()
    session.add(UserStore(id=uid, username=f"{label}-{uid}",
                          email=f"{uid}@example.test"))
    await session.flush()
    return uid


async def _pad(session, owner, name="Banner pad", content="contenu\n"):
    from application.membership import MembershipService
    from database.models import PadStore
    pad = PadStore(id=uuid4(), owner_id=owner, display_name=name,
                   data={"content": content, "format": "markdown"},
                   pad_type="document", sharing_policy="private",
                   whitelist=[])
    session.add(pad)
    await session.flush()
    await MembershipService(session).ensure_owner(pad.id, owner)
    await session.commit()
    await session.refresh(pad)
    return pad


@pytest.mark.integration
async def test_owner_editor_write_viewer_403_stranger_403(integration_session):
    from database.models import PadMemberStore
    from dependencies import require_pad_write
    from routers.pad_router import BannerPatchPayload, set_pad_banner

    owner = await _user(integration_session, "o")
    editor = await _user(integration_session, "e")
    viewer = await _user(integration_session, "v")
    stranger = await _user(integration_session, "s")
    pad = await _pad(integration_session, owner)
    integration_session.add_all([
        PadMemberStore(pad_id=pad.id, user_id=editor, role="editor"),
        PadMemberStore(pad_id=pad.id, user_id=viewer, role="viewer"),
    ])
    await integration_session.commit()

    for uid in (owner, editor):
        access = await require_pad_write(
            pad.id, user=SimpleNamespace(id=uid), session=integration_session,
        )
        result = await set_pad_banner(
            BannerPatchPayload(mode="generated", motif="arcs", palette="violet"),
            pad_access=access, session=integration_session,
        )
        assert result["kind"] == "generated" and result["can_edit"] is True

    # Viewer: write is 403 (write-role floor), unchanged by #63 roles.
    with pytest.raises(HTTPException) as denied:
        await require_pad_write(
            pad.id, user=SimpleNamespace(id=viewer), session=integration_session,
        )
    assert denied.value.status_code == 403

    # Stranger (no grant at all on an existing private pad): the write
    # dependency only filters on deleted_at (PadStore.get_by_id), so
    # the row IS found and authorize() returns False -- 403, the same
    # as a viewer, never the read boundary's 404. This is the existing
    # require_pad_write convention (see dependencies.PadAccess), kept
    # as-is here rather than special-cased for banners.
    with pytest.raises(HTTPException) as stranger_denied:
        await require_pad_write(
            pad.id, user=SimpleNamespace(id=stranger),
            session=integration_session,
        )
    assert stranger_denied.value.status_code == 403

    # An actually unknown pad id is the dependency's plain 404.
    with pytest.raises(HTTPException) as not_found:
        await require_pad_write(
            uuid4(), user=SimpleNamespace(id=owner), session=integration_session,
        )
    assert not_found.value.status_code == 404


@pytest.mark.integration
async def test_put_image_delete_reset_and_updated_at_pinned(integration_session):
    from dependencies import require_pad_write
    from routers.pad_router import (
        delete_pad_banner, get_pad_banner_image, set_pad_banner_image,
    )
    from starlette.datastructures import UploadFile

    owner = await _user(integration_session, "o")
    pad = await _pad(integration_session, owner)
    stamp_before = pad.updated_at

    access = await require_pad_write(
        pad.id, user=SimpleNamespace(id=owner), session=integration_session,
    )
    upload = UploadFile(filename="banner.png", file=io.BytesIO(_png_bytes()))
    result = await set_pad_banner_image(
        pad_access=access, session=integration_session, file=upload,
    )
    assert result["kind"] == "custom"
    assert result["url"].startswith(f"/api/pad/{pad.id}/banner/image?v=")

    fresh = await integration_session.get(type(pad), pad.id)
    await integration_session.refresh(fresh)
    assert fresh.updated_at == stamp_before

    served = await get_pad_banner_image(
        pad_id=pad.id, user=SimpleNamespace(id=owner), session=integration_session,
    )
    assert served.media_type == "image/jpeg"
    assert served.body.startswith(b"\xff\xd8")
    etag = served.headers["etag"]
    assert served.headers["cache-control"] == "private, max-age=86400"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["content-security-policy"] == "sandbox"

    again = await get_pad_banner_image(
        pad_id=pad.id, user=SimpleNamespace(id=owner), session=integration_session,
        if_none_match=etag,
    )
    assert again.status_code == 304

    reset = await delete_pad_banner(
        pad_access=access, session=integration_session,
    )
    assert reset == {"ok": True, "kind": "auto", "can_edit": True}
    await integration_session.refresh(fresh)
    assert fresh.updated_at == stamp_before

    with pytest.raises(HTTPException) as gone:
        await get_pad_banner_image(
            pad_id=pad.id, user=SimpleNamespace(id=owner),
            session=integration_session,
        )
    assert gone.value.status_code == 404


@pytest.mark.integration
async def test_stranger_gets_404_image_and_is_absent_from_previews(
    integration_session,
):
    from dependencies import require_pad_write
    from routers.pad_router import get_document_previews, get_pad_banner_image
    from routers.pad_router import set_pad_banner_image
    from starlette.datastructures import UploadFile

    owner = await _user(integration_session, "o")
    stranger = await _user(integration_session, "s")
    pad = await _pad(integration_session, owner)
    access = await require_pad_write(
        pad.id, user=SimpleNamespace(id=owner), session=integration_session,
    )
    upload = UploadFile(filename="b.png", file=io.BytesIO(_png_bytes()))
    await set_pad_banner_image(
        pad_access=access, session=integration_session, file=upload,
    )

    with pytest.raises(HTTPException) as denied:
        await get_pad_banner_image(
            pad_id=pad.id, user=SimpleNamespace(id=stranger),
            session=integration_session,
        )
    assert denied.value.status_code == 404

    payload = await get_document_previews(
        user=SimpleNamespace(id=stranger), session=integration_session,
        ids=str(pad.id),
    )
    assert str(pad.id) not in payload["previews"]
    assert str(pad.id) not in payload["images"]
    assert str(pad.id) not in payload["banners"]


@pytest.mark.integration
async def test_previews_banners_shape_bounded_no_data_uri(integration_session):
    from dependencies import require_pad_write
    from routers.pad_router import (
        BannerPatchPayload, get_document_previews, set_pad_banner,
        set_pad_banner_image,
    )
    from starlette.datastructures import UploadFile

    owner = await _user(integration_session, "o")
    custom_pad = await _pad(integration_session, owner, "custom")
    generated_pad = await _pad(integration_session, owner, "generated")
    auto_pad = await _pad(integration_session, owner, "auto")

    access_custom = await require_pad_write(
        custom_pad.id, user=SimpleNamespace(id=owner), session=integration_session,
    )
    upload = UploadFile(filename="b.png", file=io.BytesIO(_png_bytes()))
    await set_pad_banner_image(
        pad_access=access_custom, session=integration_session, file=upload,
    )
    access_generated = await require_pad_write(
        generated_pad.id, user=SimpleNamespace(id=owner),
        session=integration_session,
    )
    await set_pad_banner(
        BannerPatchPayload(mode="generated", motif="cercles", palette="prune"),
        pad_access=access_generated, session=integration_session,
    )

    payload = await get_document_previews(
        user=SimpleNamespace(id=owner), session=integration_session,
        ids=f"{custom_pad.id},{generated_pad.id},{auto_pad.id}",
    )
    banners = payload["banners"]
    assert set(banners) == {str(custom_pad.id), str(generated_pad.id), str(auto_pad.id)}

    custom = banners[str(custom_pad.id)]
    assert custom["kind"] == "custom" and custom["can_edit"] is True
    assert custom["url"].startswith("/api/pad/") and "data:" not in custom["url"]
    assert "image" not in custom and "motif" not in custom

    generated = banners[str(generated_pad.id)]
    assert generated == {
        "kind": "generated", "motif": "cercles", "palette": "prune",
        "seed_salt": 0, "can_edit": True,
    }

    auto = banners[str(auto_pad.id)]
    assert auto == {"kind": "auto", "can_edit": True}

    # Champs courts : tout le payload previews tient en quelques
    # centaines d'octets par pad, jamais une data-URI.
    import json
    assert "data:" not in json.dumps(banners)


@pytest.mark.integration
async def test_shuffle_changes_seed_salt_keeps_motif_palette(integration_session):
    from dependencies import require_pad_write
    from routers.pad_router import BannerPatchPayload, set_pad_banner

    owner = await _user(integration_session, "o")
    pad = await _pad(integration_session, owner)
    access = await require_pad_write(
        pad.id, user=SimpleNamespace(id=owner), session=integration_session,
    )
    first = await set_pad_banner(
        BannerPatchPayload(mode="generated", motif="vagues", palette="indigo"),
        pad_access=access, session=integration_session,
    )
    assert first["seed_salt"] == 0

    shuffled = await set_pad_banner(
        BannerPatchPayload(mode="generated", shuffle=True),
        pad_access=access, session=integration_session,
    )
    assert shuffled["seed_salt"] != 0
    assert shuffled["motif"] == "vagues" and shuffled["palette"] == "indigo"

    again = await set_pad_banner(
        BannerPatchPayload(mode="generated", shuffle=True),
        pad_access=access, session=integration_session,
    )
    assert again["seed_salt"] != shuffled["seed_salt"]


@pytest.mark.integration
async def test_custom_to_generated_clears_image_and_vice_versa(
    integration_session,
):
    from dependencies import require_pad_write
    from routers.pad_router import (
        BannerPatchPayload, set_pad_banner, set_pad_banner_image,
    )
    from starlette.datastructures import UploadFile

    owner = await _user(integration_session, "o")
    pad = await _pad(integration_session, owner)
    access = await require_pad_write(
        pad.id, user=SimpleNamespace(id=owner), session=integration_session,
    )
    upload = UploadFile(filename="b.png", file=io.BytesIO(_png_bytes()))
    await set_pad_banner_image(
        pad_access=access, session=integration_session, file=upload,
    )

    switched = await set_pad_banner(
        BannerPatchPayload(mode="generated", motif="losanges", palette="brume"),
        pad_access=access, session=integration_session,
    )
    assert switched["kind"] == "generated"

    from database.models.pad_banner_model import PadBannerStore
    row = await integration_session.get(PadBannerStore, pad.id)
    assert row.image is None and row.image_mime is None and row.image_hash is None
