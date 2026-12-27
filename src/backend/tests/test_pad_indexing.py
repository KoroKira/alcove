"""Server-side indexing of agent/API writes: chunking, fail-safe behaviour, real PostgreSQL."""
from uuid import uuid4

import pytest

import services.pad_indexing as indexing


def test_chunking_windows_and_edges():
    assert indexing.chunk_text("") == [] and indexing.chunk_text("  \n ") == []
    assert indexing.chunk_text("un deux trois") == ["un deux trois"]
    words = [f"w{i}" for i in range(1000)]
    chunks = indexing.chunk_text(" ".join(words))
    assert [len(c.split()) for c in chunks] == [400, 400, 320]
    assert chunks[1].split()[0] == "w340"            # 60-word overlap
    assert len(indexing.chunk_text(" ".join(words[:400]))) == 1   # no tail-only chunk


@pytest.mark.parametrize("body,expected", [
    ({"embeddings": [[0.5, 0.5]]}, [0.5, 0.5]),
    ({"embedding": [1.0]}, [1.0]),
    ({"embeddings": []}, None),
    ({}, None),
])
async def test_embed_accepts_both_ollama_response_shapes(monkeypatch, body, expected):
    import httpx

    class Client:
        async def post(self, url, json):
            assert url.endswith("/api/embed") and json["input"] == "x"
            return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    assert await indexing.embed("x", Client()) == expected


async def test_embed_returns_none_when_ollama_is_down():
    import httpx

    class Client:
        async def post(self, url, json):
            raise httpx.ConnectError("refused")

    assert await indexing.embed("x", Client()) is None


@pytest.mark.integration
async def test_index_pad_replaces_chunks_clears_empty_and_is_fail_safe(integration_session, integration_engine, monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from database.models import PadStore, UserStore
    from database.models.embedding_model import PadEmbedding

    owner = uuid4()
    integration_session.add(UserStore(id=owner, username=f"idx-{owner}", email=f"{owner}@example.test"))
    await integration_session.flush()
    pad = PadStore(id=uuid4(), owner_id=owner, display_name="Note", pad_type="document",
                   data={"content": "alpha beta gamma"}, sharing_policy="private", whitelist=[])
    integration_session.add(pad)
    await integration_session.commit()
    factory = async_sessionmaker(integration_engine, expire_on_commit=False)

    async def rows():
        async with factory() as s:
            return (await s.execute(select(PadEmbedding.chunk_text).where(PadEmbedding.pad_id == pad.id))).scalars().all()

    async def fake_embed(text, client):
        return [1.0, 0.0]
    monkeypatch.setattr(indexing, "embed", fake_embed)
    assert await indexing.index_pad(pad.id, factory) == "indexed"
    assert await rows() == ["alpha beta gamma"]

    # Ollama down: the existing index must survive untouched.
    async def down(text, client):
        return None
    monkeypatch.setattr(indexing, "embed", down)
    async with factory() as s:
        (await s.get(PadStore, pad.id)).data = {"content": "delta epsilon"}
        await s.commit()
    assert await indexing.index_pad(pad.id, factory) == "unavailable"
    assert await rows() == ["alpha beta gamma"]

    # Back up: replaced by the new content; then emptied pad clears the index.
    monkeypatch.setattr(indexing, "embed", fake_embed)
    assert await indexing.index_pad(pad.id, factory) == "indexed"
    assert await rows() == ["delta epsilon"]
    async with factory() as s:
        (await s.get(PadStore, pad.id)).data = {"content": "   "}
        await s.commit()
    assert await indexing.index_pad(pad.id, factory) == "cleared"
    assert await rows() == []

    # Trashed pads are never indexed.
    async with factory() as s:
        row = await s.get(PadStore, pad.id)
        row.data = {"content": "again"}
        from sqlalchemy import func
        row.deleted_at = func.now()
        await s.commit()
    assert await indexing.index_pad(pad.id, factory) == "skipped"


@pytest.mark.integration
async def test_backfill_indexes_only_pads_without_any_chunk(integration_session, integration_engine, monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from database.models import PadStore, UserStore
    from database.models.embedding_model import PadEmbedding

    owner = uuid4()
    integration_session.add(UserStore(id=owner, username=f"bf-{owner}", email=f"{owner}@example.test"))
    await integration_session.flush()
    missing = PadStore(id=uuid4(), owner_id=owner, display_name="Jamais indexé", pad_type="document",
                       data={"content": "référentiel waam"}, sharing_policy="private", whitelist=[])
    indexed = PadStore(id=uuid4(), owner_id=owner, display_name="Déjà indexé", pad_type="document",
                       data={"content": "nouveau texte"}, sharing_policy="private", whitelist=[])
    integration_session.add_all([missing, indexed])
    await integration_session.flush()
    integration_session.add(PadEmbedding(pad_id=indexed.id, chunk_index=0, chunk_text="ancien", embedding_vec=[0.0, 1.0] + [0.0] * 766))
    await integration_session.commit()
    factory = async_sessionmaker(integration_engine, expire_on_commit=False)

    async def chunks(pad_id):
        async with factory() as s:
            return (await s.execute(select(PadEmbedding.chunk_text).where(PadEmbedding.pad_id == pad_id))).scalars().all()

    async def down(text, client):
        return None
    monkeypatch.setattr(indexing, "embed", down)
    counts = await indexing.backfill_unindexed(factory, limit=100000, owner_id=owner)
    assert counts == {"unavailable": 1}    # stops at the first pad Ollama cannot embed
    assert await chunks(missing.id) == []

    async def fake_embed(text, client):
        return [1.0, 0.0]
    monkeypatch.setattr(indexing, "embed", fake_embed)
    await indexing.backfill_unindexed(factory, limit=100000, owner_id=owner)
    assert await chunks(missing.id) == ["référentiel waam"]
    assert await chunks(indexed.id) == ["ancien"]          # existing index untouched
    async with factory() as s:
        assert (await s.get(PadStore, missing.id)).data == {"content": "référentiel waam"}   # pad unchanged


@pytest.mark.parametrize("vector", [None, [0.5]])
async def test_purge_during_embedding_skips_pad(tmp_path, monkeypatch, vector):
    from sqlalchemy import JSON, Column, Boolean, String, Uuid, delete, select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.orm import declarative_base

    import database.models as models

    # SQLite-compatible mapping for PostgreSQL array columns. Both sessions
    # use real SQL and independent connections to the same temporary file.
    class Pad(declarative_base()):
        __tablename__ = "pads"
        id = Column(Uuid, primary_key=True)
        pad_type = Column(String)
        data = Column(JSON)
        deleted_at = Column(String)
        content_terms = Column(JSON)
        content_terms_computed = Column(Boolean, default=False)

    monkeypatch.setattr(models, "PadStore", Pad)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'race.db'}")
    factory = async_sessionmaker(engine)
    pad_id = uuid4()

    async def purge(text, client):
        async with factory.begin() as other:
            result = await other.execute(delete(Pad).where(Pad.id == pad_id))
            assert result.rowcount == 1
        return vector

    monkeypatch.setattr(indexing, "embed", purge)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Pad.metadata.create_all)
        async with factory.begin() as session:
            session.add(Pad(id=pad_id, pad_type="document", data={"content": "alpha beta"}))
        assert await indexing.index_pad(pad_id, factory) == "skipped"
        async with factory() as session:
            assert await session.scalar(select(Pad.id)) is None
    finally:
        await engine.dispose()
