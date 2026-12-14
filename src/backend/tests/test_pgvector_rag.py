"""pgvector Phase C: flag default, dimension guard, dual-write, KNN SQL."""
import asyncio
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

import config
from database.models.embedding_model import PadEmbedding, valid_vector, vector_literal

V768 = [0.1] * 768


def test_flag_off_by_default():
    assert config.RAG_PGVECTOR is False
    assert config.EMBEDDING_DIM == 768


def test_valid_vector_dimension():
    assert valid_vector(V768)
    assert not valid_vector([0.1] * 384)
    assert not valid_vector("nope")
    assert not valid_vector(None)


def test_vector_literal():
    assert vector_literal([1, -0.5]) == "[1.0,-0.5]"


def test_dual_write_and_wrong_dim_skips_vector():
    session = MagicMock()
    session.execute = AsyncMock()
    added = []
    session.add = added.append
    asyncio.run(PadEmbedding.upsert_chunks(session, uuid4(), [
        (0, "ok", V768),
        (1, "bad dim", [0.1] * 10),
    ]))
    assert added[0].embedding == V768
    assert list(added[0].embedding_vec) == V768
    assert added[0].embedding_model == config.EMBEDDING_MODEL
    assert added[1].embedding == [0.1] * 10  # JSONB copy kept
    assert added[1].embedding_vec is None    # never crashes indexing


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
