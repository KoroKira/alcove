"""Synthetic bench for attachment search (#466), SQLite harness.

Seeds 1,000 pads x 10 chunks = 10,000 indexed attachment chunks and
measures search_attachments latency/payload for a distinctive term,
a common term and a stranger (no readable pad). This exercises the
SQLite authorize_many fallback; production PostgreSQL applies the
readable_filter in SQL with a pg_trgm GIN on text_folded, so treat
these numbers as a floor for payload bounds, not a PG latency claim.
Also measures pure extraction throughput on small PDF/DOCX files.

    python3 scripts/benchmark/bench_attachment_search.py
"""
import asyncio
import base64
import io
import json
import statistics
import sys
import time
import zipfile
from pathlib import Path
from uuid import uuid4

BACKEND = Path(__file__).resolve().parents[2] / "src" / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from database.models.pad_attachment_chunk_model import PadAttachmentChunkStore  # noqa: E402
from database.models.pad_member_model import PadMemberStore  # noqa: E402
from database.models.pad_model import PadStore  # noqa: E402
from database.models.sharing_model import FolderMemberStore  # noqa: E402
from services import attachment_search as att  # noqa: E402
from services.hybrid_search import fold  # noqa: E402

OWNER, STRANGER = uuid4(), uuid4()
PADS, CHUNKS_PER_PAD = 1000, 10


async def main() -> None:
    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
        pad_cols = ", ".join(f'"{c.name}"' for c in PadStore.__table__.columns)
        await conn.execute(text(f"CREATE TABLE pad_ws.pads ({pad_cols})"))
        for model in (PadMemberStore, FolderMemberStore, PadAttachmentChunkStore):
            await conn.run_sync(
                lambda sync, m=model: m.__table__.create(sync, checkfirst=True)
            )

    started = time.perf_counter()
    async with factory() as session:
        for p in range(PADS):
            pad_id = uuid4()
            await session.execute(text(
                "INSERT INTO pad_ws.pads (id, owner_id, display_name, data,"
                " sharing_policy, whitelist, pad_type, updated_at)"
                " VALUES (:id, :o, :n, '{}', 'private', '[]', 'document',"
                " '2026-12-28T00:00:00+00:00')"
            ), {"id": pad_id.hex, "o": OWNER.hex, "n": f"Pad {p:04d}"})
            rows = []
            for c in range(CHUNKS_PER_PAD):
                body = (
                    f"chunk {c} du pad {p} fabrication additive parametre "
                    + ("zanzibar " if c == 3 else "")
                    + "remplissage " * 40
                )
                rows.append({
                    "id": uuid4(), "pad_id": pad_id,
                    "attachment_key": f"{p:064d}"[-64:],
                    "attachment_name": f"rapport-{p}.pdf", "mime": att.PDF_MIME,
                    "page": c + 1, "section": None, "chunk_index": c,
                    "text": body, "text_folded": fold(body),
                })
            from sqlalchemy import insert as sa_insert
            await session.execute(sa_insert(PadAttachmentChunkStore), rows)
        await session.commit()
    print(f"seed: {PADS} pads, {PADS * CHUNKS_PER_PAD} chunks "
          f"in {time.perf_counter() - started:.2f}s")

    for label, user, query in (
        ("distinctive term, owner", OWNER, "zanzibar"),
        ("common term, owner", OWNER, "fabrication"),
        ("distinctive term, stranger", STRANGER, "zanzibar"),
        ("absent term, owner", OWNER, "introuvable"),
    ):
        samples, payload, hits = [], 0, 0
        for _ in range(20):
            async with factory() as session:
                t0 = time.perf_counter()
                results = await att.search_attachments(session, user, query, limit=20)
                samples.append((time.perf_counter() - t0) * 1000)
            hits = len(results)
            payload = len(json.dumps(results).encode())
        samples.sort()
        print(f"{label}: hits={hits} payload={payload}B "
              f"p50={statistics.median(samples):.1f}ms "
              f"p95={samples[int(len(samples) * 0.95) - 1]:.1f}ms")

    # Extraction throughput: 100 small DOCX + chunk building.
    def docx() -> bytes:
        body = "".join(
            f"<w:p><w:r><w:t>Paragraphe {i} fabrication additive</w:t></w:r></w:p>"
            for i in range(50)
        )
        xml = ('<w:document xmlns:w="http://schemas.openxmlformats.org/'
               f'wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("word/document.xml", xml)
        return buf.getvalue()

    uri = "data:" + att.DOCX_MIME + ";base64," + base64.b64encode(docx()).decode()
    data = {"columns": [{"cards": [{"attachments": [
        {"id": "a", "name": "spec.docx", "url": uri}]}]}]}
    t0 = time.perf_counter()
    for _ in range(100):
        rows = att.build_chunk_rows(uuid4(), "kanban", data)
    elapsed = time.perf_counter() - t0
    print(f"extraction: 100 DOCX (50 paragraphs) -> {len(rows)} chunks each "
          f"in {elapsed:.2f}s ({100 / elapsed:.0f}/s)")
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
