"""Attachment search (#466): PDF/DOCX text inside pads, citations,
parent-pad rights, trash/purge, bounded extraction.

SQLite harness (same pattern as test_comments): loose pads table,
real member/folder/chunk models. Production search takes the
PostgreSQL readable_filter path; SQLite exercises the batched
authorize_many fallback with identical decisions.
"""

import asyncio
import base64
import io
import json
import zipfile
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from database.models.pad_attachment_chunk_model import PadAttachmentChunkStore
from database.models.pad_member_model import PadMemberStore
from database.models.pad_model import PadStore
from database.models.sharing_model import FolderMemberStore
from services import attachment_search as att

OWNER, VIEWER, FOLDER_VIEWER, EXPIRED, STRANGER = (uuid4() for _ in range(5))


def make_pdf(pages: list[str]) -> bytes:
    """Minimal multi-page PDF with extractable text (no reportlab)."""
    objects: list[bytes] = []
    page_ids = []
    content_ids = []
    next_id = 3
    for _ in pages:
        page_ids.append(next_id); next_id += 1
        content_ids.append(next_id); next_id += 1
    font_id = next_id
    kids = " ".join(f"{i} 0 R" for i in page_ids)
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    for page_id, content_id, page_text in zip(page_ids, content_ids, pages):
        escaped = page_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Contents {content_id} 0 R /Resources << /Font << /F1 {font_id} 0 R >> >> >>".encode()
        )
        objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n".encode())
    out.write(b"0000000000 65535 f \n")
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
    return out.getvalue()


def make_docx(paragraphs: list[tuple[str | None, str]]) -> bytes:
    body = ""
    for style, txt in paragraphs:
        ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        body += f"<w:p>{ppr}<w:r><w:t>{txt}</w:t></w:r></w:p>"
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", document)
    return buf.getvalue()


def data_uri(mime: str, raw: bytes) -> str:
    return f"data:{mime};base64," + base64.b64encode(raw).decode()


PDF = make_pdf(["Introduction generale", "Le referentiel zanzibar est en page deux", "Conclusion"])
DOCX = make_docx([
    (None, "Preambule hors section"),
    ("Heading1", "Fabrication additive"),
    (None, "Le parametre zanzibar regle la fusion"),
    ("Heading2", "Controle qualite"),
    (None, "Mesure finale"),
])


# --- extraction (pure) ----------------------------------------------------


def test_pdf_extraction_cites_pages():
    sections = att.extract_pdf_sections(PDF)
    assert [s.page for s in sections] == [1, 2, 3]
    assert "zanzibar" in sections[1].text
    assert all(s.section is None for s in sections)


def test_pdf_extraction_bounded_pages_and_chars(monkeypatch):
    monkeypatch.setattr(att, "MAX_PDF_PAGES", 2)
    assert [s.page for s in att.extract_pdf_sections(PDF)] == [1, 2]
    monkeypatch.setattr(att, "MAX_PDF_PAGES", 200)
    monkeypatch.setattr(att, "MAX_CHARS_PER_ATTACHMENT", 10)
    sections = att.extract_pdf_sections(PDF)
    assert sum(len(s.text) for s in sections) <= 10


def test_docx_extraction_cites_heading_sections():
    sections = att.extract_docx_sections(DOCX)
    by_section = {s.section: s.text for s in sections}
    assert "Preambule" in by_section[None]
    assert "zanzibar" in by_section["Fabrication additive"]
    assert "Mesure finale" in by_section["Controle qualite"]
    assert all(s.page is None for s in sections)


def test_docx_zip_bomb_and_corrupt_rejected():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for i in range(att._ZIP_MAX_ENTRIES + 1):
            archive.writestr(f"word/x{i}.xml", "<x/>")
        archive.writestr("word/document.xml", "<w:document/>")
    with pytest.raises(ValueError):
        att.extract_docx_sections(buf.getvalue())
    with pytest.raises(Exception):
        att.extract_docx_sections(b"PK\x03\x04not-a-zip")


def test_discovery_document_and_structured_dedupe_external_ignored():
    pdf_uri = data_uri(att.PDF_MIME, PDF)
    docx_uri = data_uri(att.DOCX_MIME, DOCX)
    data = {"content": f"[rapport.pdf]({pdf_uri})\n[rapport.pdf]({pdf_uri})\n"
                       f"[ext.pdf](https://example.test/x.pdf)"}
    sources = att.discover_attachments("document", data)
    assert len(sources) == 1 and sources[0].name == "rapport.pdf"

    kanban = {"columns": [{"cards": [{"attachments": [
        {"id": "a1", "name": "spec.docx", "url": docx_uri},
        {"id": "a2", "name": "lien.pdf", "url": "https://example.test/y.pdf"},
    ]}]}]}
    sources = att.discover_attachments("kanban", kanban)
    assert len(sources) == 1 and sources[0].mime == att.DOCX_MIME


def test_discovery_rejects_oversized_and_wrong_magic():
    big = data_uri(att.PDF_MIME, b"%PDF" + b"x" * (att.MAX_ATTACHMENT_BYTES + 1))
    assert att.discover_attachments("document", {"content": f"[a.pdf]({big})"}) == []
    fake = data_uri(att.PDF_MIME, b"not a pdf at all")
    assert att.discover_attachments("document", {"content": f"[a.pdf]({fake})"}) == []


def test_chunking_bounded_and_anchored():
    sections = [att.ExtractedSection(page=7, section=None, text="mot " * 5000)]
    chunks = att.chunk_sections(sections)
    assert chunks and all(len(c[2]) <= att.MAX_CHUNK_CHARS for c in chunks)
    assert all(c[0] == 7 for c in chunks)
    assert len(chunks) <= att.MAX_CHUNKS_PER_ATTACHMENT


# --- index + search + rights (SQLite) -------------------------------------


@pytest.fixture()
def factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            pad_cols = ", ".join(f'"{c.name}"' for c in PadStore.__table__.columns)
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({pad_cols})"))
            for model in (PadMemberStore, FolderMemberStore, PadAttachmentChunkStore):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(sync, checkfirst=True)
                )

    asyncio.run(setup())
    yield maker
    asyncio.run(engine.dispose())


async def add_pad(factory, *, owner=OWNER, policy="private", folder=None,
                  workspace_id=None, deleted=False, content=None, pad_type="document"):
    pad_id = uuid4()
    if content is None:
        content = f"[rapport.pdf]({data_uri(att.PDF_MIME, PDF)})"
    data = {"content": content} if pad_type == "document" else content
    async with factory() as session:
        await session.execute(text(
            "INSERT INTO pad_ws.pads (id, owner_id, display_name, data,"
            " sharing_policy, whitelist, pad_type, folder, workspace_id,"
            " deleted_at, search_text, updated_at)"
            " VALUES (:id, :o, 'Pad parent', :data, :p, '[]', :t, :f, :w, :d,"
            " :st, :u)"
        ), {
            "id": pad_id.hex, "o": owner.hex, "data": json.dumps(data),
            "p": policy, "t": pad_type, "f": folder,
            "w": workspace_id.hex if workspace_id else None,
            "d": datetime.now(timezone.utc).isoformat() if deleted else None,
            "st": json.dumps(data).lower(),
            "u": datetime.now(timezone.utc).isoformat(),
        })
        await session.commit()
    return pad_id


async def grant(factory, pad_id, user_id, role="viewer", expired=False):
    async with factory() as session:
        session.add(PadMemberStore(
            id=uuid4(), pad_id=pad_id, user_id=user_id, role=role,
            expires_at=(datetime.now(timezone.utc) - timedelta(days=1)
                        if expired else None),
        ))
        await session.commit()


def run(coro):
    return asyncio.run(coro)


def test_index_and_search_owner_with_citation(factory):
    async def scenario():
        pad_id = await add_pad(factory)
        assert await att.index_pad_attachments(pad_id, session_factory=factory) == "indexed"
        async with factory() as session:
            hits = await att.search_attachments(session, OWNER, "zanzibar")
            assert len(hits) == 1
            hit = hits[0]
            assert hit["pad_id"] == str(pad_id)
            assert hit["attachment_name"] == "rapport.pdf"
            assert hit["page"] == 2 and hit["section"] is None
            assert "zanzibar" in hit["excerpt"]
            assert hit["source_pad_id"] == str(pad_id)
            # Accent-folded query matches folded text both ways.
            assert await att.search_attachments(session, OWNER, "référentiel")
            assert await att.search_attachments(session, OWNER, "REFERENTIEL")
    run(scenario())


def test_search_rights_no_leak_inter_user(factory):
    async def scenario():
        pad_id = await add_pad(factory, folder="Projet")
        await grant(factory, pad_id, VIEWER)
        await grant(factory, pad_id, EXPIRED, expired=True)
        async with factory() as session:
            session.add(FolderMemberStore(
                id=uuid4(), owner_id=OWNER, folder="Projet",
                user_id=FOLDER_VIEWER, role="viewer",
            ))
            await session.commit()
        await att.index_pad_attachments(pad_id, session_factory=factory)
        async with factory() as session:
            assert await att.search_attachments(session, OWNER, "zanzibar")
            assert await att.search_attachments(session, VIEWER, "zanzibar")
            assert await att.search_attachments(session, FOLDER_VIEWER, "zanzibar")
            assert await att.search_attachments(session, EXPIRED, "zanzibar") == []
            assert await att.search_attachments(session, STRANGER, "zanzibar") == []
    run(scenario())


def test_search_public_pad_and_workspace_scope(factory):
    async def scenario():
        ws = uuid4()
        pad_id = await add_pad(factory, policy="public", workspace_id=ws)
        await att.index_pad_attachments(pad_id, session_factory=factory)
        async with factory() as session:
            assert await att.search_attachments(session, STRANGER, "zanzibar")
            assert await att.search_attachments(
                session, STRANGER, "zanzibar", workspace_id=ws)
            assert await att.search_attachments(
                session, STRANGER, "zanzibar", workspace_id=uuid4()) == []
    run(scenario())


def test_trashed_pad_not_searchable_and_reindex_clears(factory):
    async def scenario():
        pad_id = await add_pad(factory, deleted=True)
        # Indexing a trashed pad clears rather than resurrects.
        assert await att.index_pad_attachments(
            pad_id, session_factory=factory) == "cleared"
        async with factory() as session:
            assert await att.search_attachments(session, OWNER, "zanzibar") == []
            rows = (await session.execute(
                select(PadAttachmentChunkStore).where(
                    PadAttachmentChunkStore.pad_id == pad_id)
            )).scalars().all()
            assert rows == []
    run(scenario())


def test_removing_attachment_removes_its_text(factory):
    async def scenario():
        pad_id = await add_pad(factory)
        await att.index_pad_attachments(pad_id, session_factory=factory)
        async with factory() as session:
            await session.execute(text(
                "UPDATE pad_ws.pads SET data = :data, updated_at = :u WHERE id = :id"
            ), {"data": json.dumps({"content": "plus de piece jointe"}),
                "u": datetime.now(timezone.utc).isoformat(), "id": pad_id.hex})
            await session.commit()
        assert await att.index_pad_attachments(
            pad_id, session_factory=factory) == "cleared"
        async with factory() as session:
            assert await att.search_attachments(session, OWNER, "zanzibar") == []
    run(scenario())


def test_docx_kanban_attachment_searchable_by_section(factory):
    async def scenario():
        kanban = {"columns": [{"title": "A faire", "cards": [{
            "id": "c1", "title": "Carte",
            "attachments": [{"id": "a1", "name": "spec.docx",
                             "url": data_uri(att.DOCX_MIME, DOCX)}],
        }]}]}
        pad_id = await add_pad(factory, content=kanban, pad_type="kanban")
        assert await att.index_pad_attachments(
            pad_id, session_factory=factory) == "indexed"
        async with factory() as session:
            hits = await att.search_attachments(session, OWNER, "zanzibar")
            assert len(hits) == 1
            assert hits[0]["section"] == "Fabrication additive"
            assert hits[0]["page"] is None
            assert await att.search_attachments(session, STRANGER, "zanzibar") == []
    run(scenario())


def test_backfill_bounded_idempotent(factory):
    async def scenario():
        pad_ids = [await add_pad(factory) for _ in range(3)]
        first = await att.backfill_attachment_index(session_factory=factory, limit=2)
        assert first["scanned"] == 2 and first["next_after_id"]
        second = await att.backfill_attachment_index(
            session_factory=factory, limit=2,
            after_id=__import__("uuid").UUID(first["next_after_id"]))
        assert second["scanned"] == 1
        # Re-running the whole backfill converges: same chunk count.
        async with factory() as session:
            before = len((await session.execute(
                select(PadAttachmentChunkStore))).scalars().all())
        await att.backfill_attachment_index(session_factory=factory, limit=10)
        async with factory() as session:
            after = len((await session.execute(
                select(PadAttachmentChunkStore))).scalars().all())
            assert before == after > 0
            assert await att.search_attachments(session, OWNER, "zanzibar")
        assert len(pad_ids) == 3
    run(scenario())


def test_search_limit_and_payload_bounded(factory):
    async def scenario():
        for _ in range(5):
            pad_id = await add_pad(factory)
            await att.index_pad_attachments(pad_id, session_factory=factory)
        async with factory() as session:
            hits = await att.search_attachments(session, OWNER, "zanzibar", limit=2)
            assert len(hits) == 2
            assert all(len(h["excerpt"]) <= 260 for h in hits)
            assert all("text" not in h for h in hits)
    run(scenario())


def test_migration_f98c_idempotent_sqlite():
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, inspect, text as sa_text

    path = (Path(__file__).resolve().parents[1] / "migrations" / "versions"
            / "f466c0ffee022_pad_attachment_chunks.py")
    spec = importlib.util.spec_from_file_location("mig_f98c", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.revision == "f466c0ffee022"
    assert mig.down_revision == "f465c0ffee021"

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa_text("ATTACH DATABASE ':memory:' AS pad_ws"))
        conn.execute(sa_text("CREATE TABLE pad_ws.pads (id CHAR(32) PRIMARY KEY)"))
        with Operations.context(MigrationContext.configure(conn)):
            mig.upgrade()
            mig.upgrade()  # idempotent replay
            tables = inspect(conn).get_table_names(schema="pad_ws")
            assert "pad_attachment_chunks" in tables
            cols = {c["name"] for c in inspect(conn).get_columns(
                "pad_attachment_chunks", schema="pad_ws")}
            assert {"pad_id", "attachment_key", "page", "section",
                    "text_folded"} <= cols
            mig.downgrade()
            mig.downgrade()
            assert "pad_attachment_chunks" not in inspect(conn).get_table_names(
                schema="pad_ws")
