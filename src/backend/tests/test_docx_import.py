import asyncio
import base64
import io
import zipfile
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import ARRAY, JSON, text
from test_workspaces62_strict import env  # noqa: F401

from application import docx_import
from application.pad_writes import PadWriteService
from database.models import IdempotencyRecordStore
from routers.pad_router import pad_router

PATH = "/api/pad/import/docx"

# 1x1 transparent PNG, smallest valid PNG byte stream.
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YA"
    "AAAASUVORK5CYII="
)

DOCUMENT_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
            xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
            xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
  <w:body>
    <w:p>
      <w:pPr><w:pStyle w:val="Heading1"/></w:pPr>
      <w:r><w:t>Titre du document</w:t></w:r>
    </w:p>
    <w:p>
      <w:r><w:rPr><w:b/></w:rPr><w:t>Texte en gras</w:t></w:r>
      <w:r><w:t> et normal.</w:t></w:r>
    </w:p>
    <w:p>
      <w:hyperlink r:id="rId1">
        <w:r><w:t>lien externe</w:t></w:r>
      </w:hyperlink>
    </w:p>
    <w:p>
      <w:hyperlink w:anchor="_Toc1">
        <w:r><w:t>section interne</w:t></w:r>
      </w:hyperlink>
    </w:p>
    <w:p>
      <w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>
      <w:r><w:t>Item de liste</w:t></w:r>
    </w:p>
    <w:p>
      <w:r>
        <w:drawing>
          <a:graphic><a:graphicData>
            <pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">
              <pic:blipFill><a:blip r:embed="rId2"/></pic:blipFill>
            </pic:pic>
          </a:graphicData></a:graphic>
        </w:drawing>
      </w:r>
    </w:p>
    <w:tbl>
      <w:tr>
        <w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>
          <w:p><w:r><w:t>Fusion</w:t></w:r></w:p>
        </w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:p><w:r><w:t>A1</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>B1</w:t></w:r></w:p></w:tc>
      </w:tr>
    </w:tbl>
  </w:body>
</w:document>"""

RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1"
    Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"
    Target="https://example.test/page" TargetMode="External"/>
  <Relationship Id="rId2"
    Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
    Target="media/image1.png"/>
</Relationships>"""

CORE_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
                    xmlns:dc="http://purl.org/dc/elements/1.1/">
  <dc:title>Mon Titre DOCX</dc:title>
</cp:coreProperties>"""


def make_docx(
    document_xml=DOCUMENT_XML, rels_xml=RELS_XML, core_xml=CORE_XML, media=TINY_PNG,
    extra_entries=0,
):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("_rels/.rels", "<Relationships/>")
        zf.writestr("word/document.xml", document_xml)
        if rels_xml is not None:
            zf.writestr("word/_rels/document.xml.rels", rels_xml)
        if core_xml is not None:
            zf.writestr("docProps/core.xml", core_xml)
        if media is not None:
            zf.writestr("word/media/image1.png", media)
        for i in range(extra_entries):
            zf.writestr(f"word/media/filler{i}.bin", b"x")
    return buffer.getvalue()


@pytest.fixture
def docx(env, monkeypatch):  # noqa: F811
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
            await session.execute(text(_loose_idempotency()))
            await session.commit()

    asyncio.run(setup())
    return client, factory, state


def _loose_idempotency():
    cols = ", ".join(f'"{c.name}"' for c in IdempotencyRecordStore.__table__.columns)
    return f"CREATE TABLE pad_ws.{IdempotencyRecordStore.__tablename__} ({cols})"


def test_dry_run_reports_mapped_and_unmapped(docx):
    client, factory, _ = docx
    response = client.post(PATH, content=make_docx())
    assert response.is_success, response.text
    body = response.json()
    assert body["dry_run"] is True
    assert body["status"] == "would_create"
    assert body["title"] == "Mon Titre DOCX"
    assert body["stats"] == {
        "headings": 1,
        "tables": 1,
        "images_mapped": 1,
        "images_unmapped": 0,
        "links_mapped": 1,
        "links_unmapped": 1,
    }
    joined = " ".join(body["warnings"])
    assert "signet non pris en charge" in joined
    assert "Fusions de cellules" in joined

    async def verify_untouched():
        async with factory() as session:
            assert not await session.scalar(
                text("SELECT count(*) FROM pad_ws.pads WHERE source_type = 'docx-import'")
            )

    asyncio.run(verify_untouched())


def test_idempotent_reimport_creates_once(docx):
    client, factory, _ = docx
    data = make_docx()
    write = PATH + "?dry_run=false"

    first = client.post(write, content=data)
    assert first.json()["status"] == "created"
    pad_id = first.json()["id"]

    second = client.post(write, content=data)
    assert second.json()["status"] == "duplicate"
    assert second.json().get("id") in (None, pad_id)

    async def verify():
        async with factory() as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT display_name, source_type, data FROM pad_ws.pads "
                        "WHERE source_type = 'docx-import'"
                    )
                )
            ).all()
            assert len(rows) == 1
            assert rows[0].display_name == "Mon Titre DOCX"
            assert rows[0].source_type == "docx-import"
            content = rows[0].data
            assert "# Titre du document" in content
            assert "**Texte en gras**" in content
            assert "[lien externe](https://example.test/page)" in content
            assert "section interne" in content
            assert "[[section interne]]" not in content
            assert "- Item de liste" in content
            assert "data:image/png;base64," in content
            assert "| Fusion |" in content

    asyncio.run(verify())


def test_invalid_file_rejected(docx):
    client, _, _ = docx
    response = client.post(PATH, content=b"not a docx")
    assert response.status_code == 422


def test_raw_size_cap(docx):
    client, _, _ = docx
    response = client.post(PATH, content=b"x" * (docx_import.MAX_BYTES + 1))
    assert response.status_code == 413


def test_zip_entry_count_bound_refused(docx):
    client, _, _ = docx
    data = make_docx(extra_entries=docx_import._ZIP_MAX_ENTRIES + 10)
    response = client.post(PATH, content=data)
    assert response.status_code == 422
    assert "complexe" in response.json()["detail"]


def test_oversized_image_skipped_with_warning(docx, monkeypatch):
    client, _, _ = docx
    monkeypatch.setattr(docx_import, "MAX_IMAGE_BYTES", 4)
    response = client.post(PATH, content=make_docx())
    body = response.json()
    assert body["stats"]["images_mapped"] == 0
    assert body["stats"]["images_unmapped"] == 1
    assert any("trop volumineuse" in w for w in body["warnings"])


def test_max_images_cap(docx, monkeypatch):
    client, _, _ = docx
    monkeypatch.setattr(docx_import, "MAX_IMAGES", 0)
    response = client.post(PATH, content=make_docx())
    body = response.json()
    assert body["stats"]["images_mapped"] == 0
    assert body["stats"]["images_unmapped"] == 1
    assert any("maximum 0 images" in w for w in body["warnings"])


def test_filename_fallback_title(docx):
    client, _, _ = docx
    data = make_docx(core_xml=None)
    response = client.post(PATH + "?filename=rapport-final.docx", content=data)
    assert response.json()["title"] == "rapport-final"
