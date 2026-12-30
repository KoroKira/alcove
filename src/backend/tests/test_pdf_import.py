import asyncio
import zlib
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import ARRAY, JSON, text
from test_workspaces62_strict import env  # noqa: F401

from application import pdf_import
from application.pad_writes import PadWriteService
from database.models import IdempotencyRecordStore
from routers.pad_router import pad_router

PATH = "/api/pad/import/pdf"


def _flate_obj(number, body_dict_extra, stream_bytes):
    compressed = zlib.compress(stream_bytes)
    return number, (
        f"<< {body_dict_extra} /Length {len(compressed)} /Filter /FlateDecode >>\n"
        "stream\n"
    ).encode("latin-1") + compressed + b"\nendstream"


def make_pdf(
    title_text=b"Titre Principal",
    body_text=b"Paragraphe normal avec un lien.",
    title_size=24,
    body_size=11,
    with_image=True,
    with_link=True,
    link_url=b"https://example.test/doc",
    extra_pages=0,
):
    objs = {}

    content = (
        b"BT /F1 %d Tf 72 700 Td (" % title_size + title_text + b") Tj ET\n"
        b"BT /F1 %d Tf 72 670 Td (" % body_size + body_text + b") Tj ET\n"
    )
    if with_image:
        img_raw = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 0])
        img_compressed = zlib.compress(img_raw)
        objs[4] = (
            b"<< /Type /XObject /Subtype /Image /Width 2 /Height 2 "
            b"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode "
            b"/Length %d >>\nstream\n" % len(img_compressed) + img_compressed + b"\nendstream"
        )
        content += b"q 100 0 0 100 72 500 cm /Im1 Do Q\n"

    content_compressed = zlib.compress(content)
    objs[5] = (
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(content_compressed)
        + content_compressed + b"\nendstream"
    )
    objs[6] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"

    resources = b"/Font << /F1 6 0 R >>"
    if with_image:
        resources += b" /XObject << /Im1 4 0 R >>"
    annots = b" /Annots [7 0 R]" if with_link else b""
    objs[3] = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << " + resources + b" >> "
        b"/Contents 5 0 R" + annots + b" >>"
    )
    if with_link:
        objs[7] = (
            b"<< /Type /Annot /Subtype /Link /Rect [72 600 200 620] "
            b"/A << /Type /Action /S /URI /URI (" + link_url + b") >> >>"
        )

    kids = [3]
    extra_page_ids = []
    next_id = 8
    for _ in range(extra_pages):
        pid = next_id
        next_id += 1
        extra_page_ids.append(pid)
        objs[pid] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 6 0 R >> >> /Contents 5 0 R >>"
        )
        kids.append(pid)

    objs[2] = (
        b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids) + b"] "
        b"/Count %d >>" % len(kids)
    )
    objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>"

    order = [1, 2, 3] + ([4] if with_image else []) + [5, 6] + ([7] if with_link else []) + extra_page_ids
    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for n in order:
        offsets[n] = len(out)
        out += b"%d 0 obj\n" % n + objs[n] + b"\nendobj\n"
    xref_offset = len(out)
    max_id = max(order) + 1
    out += b"xref\n0 %d\n" % max_id
    out += b"0000000000 65535 f \n"
    for n in range(1, max_id):
        out += b"%010d 00000 n \n" % offsets.get(n, 0)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (max_id, xref_offset)
    return bytes(out)


@pytest.fixture
def pdf(env, monkeypatch):  # noqa: F811
    client, factory, state = env
    client.app.include_router(pad_router, prefix="/api/pad")
    monkeypatch.setattr(
        "application.tag_control.rules_for_creation_tags", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(PadWriteService, "_reindex", lambda *args: None)
    monkeypatch.setattr("application.pad_writes.schedule_pad_event", lambda *args: None)

    async def setup():
        async with factory() as session:
            dialect = session.get_bind().dialect
            dialect.colspecs = {**dialect.colspecs, ARRAY: JSON}
            await session.execute(text("ALTER TABLE pad_ws.pads ADD COLUMN search_text TEXT"))
            cols = ", ".join(f'"{c.name}"' for c in IdempotencyRecordStore.__table__.columns)
            await session.execute(
                text(f"CREATE TABLE pad_ws.{IdempotencyRecordStore.__tablename__} ({cols})")
            )
            await session.commit()

    asyncio.run(setup())
    return client, factory, state


def test_dry_run_reports_mapped_and_unmapped(pdf):
    client, factory, _ = pdf
    response = client.post(PATH, content=make_pdf())
    assert response.is_success, response.text
    body = response.json()
    assert body["dry_run"] is True
    assert body["status"] == "would_create"
    assert body["stats"]["pages"] == 1
    assert body["stats"]["headings"] == 1
    assert body["stats"]["images_mapped"] == 1
    assert body["stats"]["links_mapped"] == 1
    assert body["stats"]["tables"] == 0
    assert any("Tableaux" in w and "non pris en charge" in w for w in body["warnings"])

    async def verify_untouched():
        async with factory() as session:
            assert not await session.scalar(
                text("SELECT count(*) FROM pad_ws.pads WHERE source_type = 'pdf-import'")
            )

    asyncio.run(verify_untouched())


def test_idempotent_reimport_creates_once(pdf):
    client, factory, _ = pdf
    data = make_pdf()
    write = PATH + "?dry_run=false&filename=rapport.pdf"

    first = client.post(write, content=data)
    assert first.json()["status"] == "created"
    second = client.post(write, content=data)
    assert second.json()["status"] == "duplicate"

    async def verify():
        async with factory() as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT display_name, source_type, data FROM pad_ws.pads "
                        "WHERE source_type = 'pdf-import'"
                    )
                )
            ).all()
            assert len(rows) == 1
            assert rows[0].display_name == "rapport"
            content = rows[0].data
            assert "# Titre Principal" in content
            assert "Paragraphe normal avec un lien." in content
            assert "data:image/png;base64," in content
            assert "<https://example.test/doc>" in content

    asyncio.run(verify())


def test_invalid_file_rejected(pdf):
    client, _, _ = pdf
    assert client.post(PATH, content=b"not a pdf").status_code == 422


def test_raw_size_cap(pdf):
    client, _, _ = pdf
    assert client.post(PATH, content=b"x" * (pdf_import.MAX_BYTES + 1)).status_code == 413


def test_page_count_bound_refused(pdf, monkeypatch):
    client, _, _ = pdf
    monkeypatch.setattr(pdf_import, "MAX_PAGES", 2)
    data = make_pdf(extra_pages=3)
    response = client.post(PATH, content=data)
    assert response.status_code == 422
    assert "trop long" in response.json()["detail"]


def test_oversized_image_skipped_with_warning(pdf, monkeypatch):
    client, _, _ = pdf
    monkeypatch.setattr(pdf_import, "MAX_IMAGE_BYTES", 4)
    body = client.post(PATH, content=make_pdf()).json()
    assert body["stats"]["images_mapped"] == 0
    assert body["stats"]["images_unmapped"] == 1
    assert any("trop volumineuse" in w for w in body["warnings"])


def test_unsafe_link_scheme_flagged_unmapped(pdf):
    client, _, _ = pdf
    data = make_pdf(link_url=b"javascript:alert(1)")
    body = client.post(PATH, content=data).json()
    assert body["stats"]["links_mapped"] == 0
    assert body["stats"]["links_unmapped"] == 1


def test_no_headings_without_size_contrast(pdf):
    client, _, _ = pdf
    data = make_pdf(title_text=b"Ligne A", body_text=b"Ligne B", title_size=11, body_size=11)
    assert client.post(PATH, content=data).json()["stats"]["headings"] == 0
