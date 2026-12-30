import asyncio
import base64
import io
import zipfile
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import ARRAY, JSON, text
from test_workspaces62_strict import env  # noqa: F401

from application import confluence_import
from application.pad_writes import PadWriteService
from database.models import IdempotencyRecordStore
from routers.pad_router import pad_router

PATH = "/api/pad/import/confluence-zip"

TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YA"
    "AAAASUVORK5CYII="
)

INDEX_HTML = b"<html><head><title>Index</title></head><body><p>Sommaire</p></body></html>"

PAGE_A = """<html><head><title>Page Alpha</title></head>
<body>
  <h1 id="title-heading">Page Alpha</h1>
  <p>Texte <strong>important</strong> avec un <a href="https://example.test/ext">lien externe</a>.</p>
  <p>Voir aussi <a href="98766.html">la page Beta</a> et <a href="99999.html">une page absente</a>.</p>
  <p>Ancre interne : <a href="#section-2">section 2</a>.</p>
  <table><tr><th colspan="2">Titre</th></tr><tr><td>A1</td><td>B1</td></tr></table>
  <ul><li>Un</li><li>Deux</li></ul>
  <p><img src="attachments/98765/1/photo.png" alt="une photo"/></p>
</body></html>"""

PAGE_B = """<html><head><title>Page Beta</title></head>
<body><h1>Page Beta</h1><p>Contenu de la page Beta.</p></body></html>"""


def make_zip(include_index=True, extra_entries=0):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        if include_index:
            zf.writestr("index.html", INDEX_HTML)
        zf.writestr("98765.html", PAGE_A)
        zf.writestr("98766.html", PAGE_B)
        zf.writestr("attachments/98765/1/photo.png", TINY_PNG)
        for i in range(extra_entries):
            zf.writestr(f"filler{i}.bin", b"x")
    return buffer.getvalue()


@pytest.fixture
def confluence(env, monkeypatch):  # noqa: F811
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


def test_dry_run_reports_pages_and_skips_index(confluence):
    client, factory, _ = confluence
    response = client.post(PATH, content=make_zip())
    assert response.is_success, response.text
    body = response.json()
    assert body["dry_run"] is True
    by_name = {item["name"]: item for item in body["items"]}
    assert by_name["Page Alpha"]["status"] == "would_create"
    assert by_name["Page Beta"]["status"] == "would_create"
    assert by_name["index.html"]["status"] == "skipped"

    alpha = by_name["Page Alpha"]
    assert alpha["stats"] == {
        "headings": 1, "tables": 1, "images_mapped": 1, "images_unmapped": 0,
        "links_mapped": 2, "links_unmapped": 2,
    }
    joined = " ".join(alpha["warnings"])
    assert "Page liée introuvable" in joined
    assert "Ancre de page non prise en charge" in joined
    assert "Fusions de cellules" in " ".join(body["warnings"])

    async def verify_untouched():
        async with factory() as session:
            assert not await session.scalar(
                text("SELECT count(*) FROM pad_ws.pads WHERE source_type = 'confluence-import'")
            )

    asyncio.run(verify_untouched())


def test_idempotent_reimport_creates_one_pad_per_page(confluence):
    client, factory, _ = confluence
    data = make_zip()
    write = PATH + "?dry_run=false"

    first = client.post(write, content=data).json()
    assert [i["status"] for i in first["items"] if i["name"] != "index.html"] == ["created", "created"]

    second = client.post(write, content=data).json()
    assert [i["status"] for i in second["items"] if i["name"] != "index.html"] == ["duplicate", "duplicate"]

    async def verify():
        async with factory() as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT display_name, source_type, data FROM pad_ws.pads "
                        "WHERE source_type = 'confluence-import' ORDER BY display_name"
                    )
                )
            ).all()
            assert len(rows) == 2
            alpha = next(r for r in rows if r.display_name == "Page Alpha")
            assert "[[Page Beta|la page Beta]]" in alpha.data
            assert "[lien externe](https://example.test/ext)" in alpha.data
            assert "data:image/png;base64," in alpha.data
            assert "| Titre |" in alpha.data
            assert "section 2" in alpha.data
            assert "[[section 2]]" not in alpha.data

    asyncio.run(verify())


def test_invalid_file_rejected(confluence):
    client, _, _ = confluence
    assert client.post(PATH, content=b"not a zip").status_code == 422


def test_no_html_page_rejected(confluence):
    client, _, _ = confluence
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("readme.txt", "hello")
    response = client.post(PATH, content=buffer.getvalue())
    assert response.status_code == 422
    assert "aucune page HTML" in response.json()["detail"]


def test_raw_size_cap(confluence):
    client, _, _ = confluence
    assert client.post(PATH, content=b"x" * (confluence_import.MAX_BYTES + 1)).status_code == 413


def test_zip_entry_count_bound_refused(confluence, monkeypatch):
    client, _, _ = confluence
    monkeypatch.setattr(confluence_import, "_ZIP_MAX_ENTRIES", 3)
    response = client.post(PATH, content=make_zip())
    assert response.status_code == 422
    assert "complexe" in response.json()["detail"]
