"""pgvector: single storage (#26), dimension guard, single write, KNN SQL."""
import asyncio
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

import config
from database.models.embedding_model import PadEmbedding, valid_vector, vector_literal

V768 = [0.1] * 768


def test_pgvector_is_the_only_embedding_storage():
    """#26: no JSONB column, no read-path flag left to flip."""
    assert config.EMBEDDING_DIM == 768
    assert not hasattr(config, "RAG_PGVECTOR")
    columns = set(PadEmbedding.__table__.columns.keys())
    assert "embedding_vec" in columns
    assert "embedding" not in columns


def test_valid_vector_dimension():
    assert valid_vector(V768)
    assert not valid_vector([0.1] * 384)
    assert not valid_vector("nope")
    assert not valid_vector(None)


def test_vector_literal():
    assert vector_literal([1, -0.5]) == "[1.0,-0.5]"


def test_single_write_and_wrong_dim_keeps_text_without_vector(caplog):
    session = MagicMock()
    session.execute = AsyncMock()
    added = []
    session.add = added.append
    asyncio.run(PadEmbedding.upsert_chunks(session, uuid4(), [
        (0, "ok", V768),
        (1, "bad dim", [0.1] * 10),
    ]))
    assert list(added[0].embedding_vec) == V768
    assert added[0].embedding_model == config.EMBEDDING_MODEL
    assert added[1].chunk_text == "bad dim"  # text kept, re-embeddable
    assert added[1].embedding_vec is None    # never crashes indexing
    assert "vector column skipped" in caplog.text


def test_knn_statement_is_visibility_scoped_and_ordered():
    stmt = PadEmbedding._knn_stmt(uuid4(), V768, 20)
    sql = str(stmt.compile(compile_kwargs={"literal_binds": False}))
    assert "<=>" in sql
    assert "embedding_vec IS NOT NULL" in sql
    assert "ORDER BY" in sql and "LIMIT" in sql
    assert "pads" in sql  # joined for readable_filter


@pytest.mark.integration
async def test_pgvector_knn_visibility_and_order(integration_session):
    """Real pgvector: nearest readable chunk wins, private pad never leaks."""
    from sqlalchemy import text
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore

    s = integration_session
    owner, other = UserStore(id=uuid4(), username="pgv-owner", email="pgv-owner@example.test"), \
        UserStore(id=uuid4(), username="pgv-other", email="pgv-other@example.test")
    s.add_all([owner, other])
    await s.flush()
    mine = PadStore(id=uuid4(), owner_id=owner.id, display_name="mine", data={})
    secret = PadStore(id=uuid4(), owner_id=other.id, display_name="secret", data={})
    s.add_all([mine, secret])
    await s.flush()
    near = [1.0] + [0.0] * 767
    far = [0.0, 1.0] + [0.0] * 766
    await PadEmbedding.upsert_chunks(s, mine.id, [(0, "near", near), (1, "far", far)])
    await PadEmbedding.upsert_chunks(s, secret.id, [(0, "secret-near", near)])
    await s.flush()

    rows = await PadEmbedding.knn(s, owner.id, near, 10)
    texts = [r.chunk_text for r in rows]
    assert texts[0] == "near" and rows[0].score > 0.99
    assert "secret-near" not in texts
    assert texts.index("near") < texts.index("far")

    ext = (await s.execute(text(
        "SELECT 1 FROM pg_extension WHERE extname = 'vector'"
    ))).scalar_one_or_none()
    assert ext == 1
    idx = (await s.execute(text(
        "SELECT 1 FROM pg_indexes WHERE indexname = "
        "'ix_pad_embeddings_embedding_vec_hnsw'"
    ))).scalar_one_or_none()
    assert idx == 1


def test_every_knn_widens_the_hnsw_scan_before_querying():
    """knn / related_knn / semantic_top_chunks all set ef_search and the
    iterative scan first: the readable filter runs after the index."""
    async def run():
        for call, limit in (
            (lambda s: PadEmbedding.knn(s, uuid4(), V768, 10), 10),
            (lambda s: PadEmbedding.related_knn(
                s, uuid4(), V768, 250, exclude_pad_id=uuid4()), 250),
            (lambda s: PadEmbedding.semantic_top_chunks(
                s, uuid4(), V768, [], limit=5000), 1000),
        ):
            session = MagicMock()
            session.execute = AsyncMock(return_value=MagicMock(
                all=MagicMock(return_value=[])))
            await call(session)
            first = session.execute.await_args_list[0].args[0]
            sql = str(first.compile(compile_kwargs={"literal_binds": True}))
            assert "hnsw.ef_search" in sql and f"'{max(40, limit)}'" in sql
            assert "hnsw.iterative_scan" in sql and "relaxed_order" in sql
            assert session.execute.await_count == 2
    asyncio.run(run())


@pytest.mark.integration
async def test_pgvector_knn_not_starved_by_unreadable_neighbours(
    integration_session,
):
    """Regression (#26): 200 foreign private chunks nearer than the
    caller's only chunk used to fill the default 40-candidate HNSW page,
    so the readable filter left knn() empty. Dense, distinct vectors
    (the realistic shape for an ANN index), foreign rows never leak."""
    import math
    import random

    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore

    rnd = random.Random(26)

    def unit(v):
        norm = math.sqrt(sum(x * x for x in v))
        return [x / norm for x in v]

    query = unit([rnd.gauss(0, 1) for _ in range(768)])

    def around(noise):
        return unit([x + rnd.gauss(0, noise) for x in query])

    s = integration_session
    suffix = uuid4().hex[:8]
    owner = UserStore(id=uuid4(), username=f"pgv-starve-o-{suffix}",
                      email=f"pgv-starve-o-{suffix}@example.test")
    other = UserStore(id=uuid4(), username=f"pgv-starve-x-{suffix}",
                      email=f"pgv-starve-x-{suffix}@example.test")
    s.add_all([owner, other])
    await s.flush()
    mine = PadStore(id=uuid4(), owner_id=owner.id, display_name="mine",
                    data={}, sharing_policy="private", whitelist=[])
    foreign = [
        PadStore(id=uuid4(), owner_id=other.id, display_name=f"f{i}",
                 data={}, sharing_policy="private", whitelist=[])
        for i in range(200)
    ]
    s.add_all([mine, *foreign])
    await s.flush()
    for pad in foreign:
        await PadEmbedding.upsert_chunks(
            s, pad.id, [(0, "foreign", around(0.02))])
    await PadEmbedding.upsert_chunks(s, mine.id, [(0, "mine", around(0.2))])
    await s.flush()

    rows = await PadEmbedding.knn(s, owner.id, query, 10)
    assert [r.chunk_text for r in rows] == ["mine"]
    rows = await PadEmbedding.knn(s, other.id, query, 150)
    assert len(rows) == 150
    assert {r.chunk_text for r in rows} == {"foreign"}
    scores = [r.score for r in rows]
    assert scores == sorted(scores, reverse=True)
