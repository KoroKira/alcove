"""Bounded /related-pads after the 2026-12-19 12:15 prod OOM.

The endpoint used to load every readable chunk's JSONB embedding and
chunk_text into the app process (33,969 chunks / ~26M floats on the
real library; cgroup 4 Gio, exit 137). It now ranks through bounded
pgvector KNN per (sampled) target chunk, with an exact streamed
fallback over the same embedding_vec column when the KNN errors (the
JSONB column itself is gone since #26). These tests pin: the bounds,
max-pool equivalence with the exact ranking, target exclusion,
owner/workspace scope, provenance, and that the primary path never
scans the library.
"""

import math
from types import SimpleNamespace
from uuid import uuid4

import pytest


def _vec(*coords):
    """768-dim vector from (index, value) pairs."""
    vec = [0.0] * 768
    for index, value in coords:
        vec[index] = value
    return vec


# --- bounds + pure ranking equivalence (unit) ------------------------------

@pytest.mark.parametrize(
    "top_k,effective,per_vector",
    [
        (5, 5, 250),
        (1, 1, 200),
        (20, 20, 1000),
        (50, 50, 1000),
        (10_000, 50, 1000),
        (0, 0, 200),
        (-3, 0, 200),
    ],
)
def test_related_limits_are_bounded(top_k, effective, per_vector):
    from routers.ai.rag import _related_limits

    assert _related_limits(top_k) == (effective, per_vector)


def test_merge_related_rows_matches_legacy_max_pool():
    from routers.ai.rag import _merge_related_rows, _rank_related, _sorted_related

    target_id, pad_a, pad_b, pad_c = uuid4(), uuid4(), uuid4(), uuid4()
    targets = [[1.0, 0.0], [0.0, 1.0]]
    chunks = [
        (pad_a, "A", [0.9, 0.1]),
        (pad_a, "A", [0.0, 1.0]),      # A's best is via target chunk 2
        (pad_b, "B", [0.8, 0.6]),
        (pad_b, "B", [-1.0, 0.0]),
        (pad_c, "C", [-0.5, -0.5]),    # all-negative: legacy floors at 0
        (target_id, "self", [1.0, 0.0]),
    ]
    legacy = _rank_related(
        targets,
        [SimpleNamespace(pad_id=p, display_name=n, embedding_vec=e)
         for p, n, e in chunks],
        target_id,
    )
    # Simulate pgvector: one KNN result set per target vector, every
    # candidate chunk scored against that single vector.
    best = {}
    for target in targets:
        tn = math.sqrt(sum(x * x for x in target))
        rows = []
        for pad_id, name, emb in chunks:
            rn = math.sqrt(sum(x * x for x in emb))
            score = sum(x * y for x, y in zip(target, emb)) / (tn * rn)
            rows.append(SimpleNamespace(
                pad_id=pad_id, display_name=name, score=score))
        _merge_related_rows(best, rows, target_id)
    merged = _sorted_related(best)

    assert [pid for _s, pid, _n in merged] == [pid for _s, pid, _n in legacy]
    assert target_id not in [pid for _s, pid, _n in merged]
    for (ms, _p, _n), (ls, _p2, _n2) in zip(merged, legacy):
        assert ms == pytest.approx(ls, abs=1e-9)


def test_related_knn_statement_excludes_target_and_chunk_text():
    from database.models.embedding_model import PadEmbedding

    stmt = PadEmbedding._knn_stmt(
        uuid4(), _vec((0, 1.0)), 250,
        exclude_pad_id=uuid4(), include_chunk_text=False,
    )
    sql = str(stmt.compile(compile_kwargs={"literal_binds": False}))
    assert "<=>" in sql
    assert "embedding_vec IS NOT NULL" in sql
    assert "pad_embeddings.pad_id !=" in sql
    assert "chunk_text" not in sql
    assert "LIMIT" in sql


def test_stream_statement_never_selects_chunk_text():
    from database.models.embedding_model import PadEmbedding

    sql = str(PadEmbedding._stream_stmt(uuid4()).compile(
        compile_kwargs={"literal_binds": False}))
    assert "chunk_text" not in sql
    assert "embedding_vec" in sql


async def test_fallback_streamed_merges_across_batches(monkeypatch):
    from database.models.embedding_model import PadEmbedding
    from routers.ai.rag import _related_fallback_streamed

    target_id, pad_a, pad_b = uuid4(), uuid4(), uuid4()
    rows = [
        SimpleNamespace(pad_id=pad_a, display_name="A", embedding_vec=[0.0, 1.0])
        for _ in range(600)
    ]
    # The winning chunks sit in the last streamed batch.
    rows.append(SimpleNamespace(
        pad_id=pad_b, display_name="B", embedding_vec=[0.8, 0.6]))
    rows.append(SimpleNamespace(
        pad_id=pad_a, display_name="A", embedding_vec=[1.0, 0.0]))
    rows.append(SimpleNamespace(
        pad_id=target_id, display_name="self", embedding_vec=[1.0, 0.0]))

    async def fake_stream(session, owner_id, workspace_id=None, batch_size=256):
        assert batch_size <= 256
        for row in rows:
            yield row

    monkeypatch.setattr(PadEmbedding, "stream_for_owner", fake_stream)
    scored = await _related_fallback_streamed(
        None, uuid4(), None, [[1.0, 0.0]], target_id
    )
    assert [(pid, round(s, 3)) for s, pid, _n in scored] == [
        (pad_a, 1.0), (pad_b, 0.8)]


# --- endpoint on real PostgreSQL + pgvector (integration) ------------------

async def _fixture(session):
    from database.models.embedding_model import PadEmbedding
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import (
        WorkspaceMemberStore,
        WorkspaceStore,
    )

    suffix = uuid4().hex[:8]
    owner, other, ws1, ws2 = uuid4(), uuid4(), uuid4(), uuid4()
    for uid, name in [(owner, "owner"), (other, "other")]:
        session.add(UserStore(
            id=uid, username=f"rel-{name}-{suffix}",
            email=f"rel-{name}-{suffix}@example.test",
        ))
    for wid, name in [(ws1, "one"), (ws2, "two")]:
        session.add(WorkspaceStore(
            id=wid, name=f"REL {name} {suffix}", owner_id=owner,
            is_default=False,
        ))
    await session.flush()
    session.add(WorkspaceMemberStore(
        workspace_id=ws1, user_id=owner, role="owner"))
    session.add(WorkspaceMemberStore(
        workspace_id=ws2, user_id=owner, role="owner"))
    await session.flush()

    def pad(name, owner_id=owner, workspace_id=ws1, **kwargs):
        pid = uuid4()
        session.add(PadStore(
            id=pid, owner_id=owner_id,
            display_name=f"rel {name} {suffix}",
            data={"content": name, "format": "markdown"},
            sharing_policy="private", whitelist=[],
            pad_type="document", tags=[], workspace_id=workspace_id,
            **kwargs,
        ))
        return pid

    pads = {
        "target": pad("target"),
        "a": pad("a", source_type="pdf", source_author="Auteur A"),
        "b": pad("b"),
        "c": pad("c", workspace_id=ws2),
        "far": pad("far"),
        "foreign": pad("foreign", owner_id=other, workspace_id=None),
    }
    await session.flush()
    chunks = {
        "target": [(0, "t0", _vec((0, 1.0))), (1, "t1", _vec((1, 1.0)))],
        "a": [(0, "a0", _vec((0, 0.9), (2, 0.1))),
              (1, "a1", _vec((3, 1.0)))],
        "b": [(0, "b0", _vec((1, 0.8), (2, 0.6)))],
        "c": [(0, "c0", _vec((0, 0.5), (2, math.sqrt(0.75))))],
        "far": [(0, "f0", _vec((4, 1.0)))],
        "foreign": [(0, "x0", _vec((0, 1.0)))],
    }
    for key, rows in chunks.items():
        await PadEmbedding.upsert_chunks(session, pads[key], rows)
    await session.commit()
    return owner, ws1, ws2, pads


@pytest.mark.integration
async def test_related_pads_pgvector_equivalence_scope_provenance(
    integration_session, monkeypatch
):
    import routers.ai.rag as rag
    from database.models.embedding_model import PadEmbedding

    owner, ws1, _ws2, pads = await _fixture(integration_session)
    user = SimpleNamespace(id=owner)

    # Exact expected ranking over the same rows, computed in the
    # test only (small fixture; production must never load it all).
    legacy_rows = [
        row async for row in PadEmbedding.stream_for_owner(
            integration_session, owner)
    ]
    legacy = rag._rank_related(
        [_vec((0, 1.0)), _vec((1, 1.0))], legacy_rows, pads["target"])
    legacy_top = [pid for s, pid, _n in legacy[:5] if s >= 0.35]

    def forbidden(*args, **kwargs):
        raise AssertionError("library scan must not run on the pgvector path")

    monkeypatch.setattr(PadEmbedding, "stream_for_owner", forbidden)

    result = await rag.related_pads(
        rag.RelatedPadsRequest(pad_id=str(pads["target"])),
        user, integration_session,
    )
    related = result["related"]
    assert [r["pad_id"] for r in related] == [str(p) for p in legacy_top]
    assert [r["pad_id"] for r in related] == [
        str(pads["a"]), str(pads["b"]), str(pads["c"])]
    assert related[0]["score"] == pytest.approx(0.994, abs=0.002)
    assert related[1]["score"] == pytest.approx(0.8, abs=0.002)
    assert related[2]["score"] == pytest.approx(0.5, abs=0.002)
    # Provenance preserved, target/foreign/far absent.
    assert related[0]["source_type"] == "pdf"
    assert related[0]["source_author"] == "Auteur A"
    returned = {r["pad_id"] for r in related}
    assert str(pads["target"]) not in returned
    assert str(pads["foreign"]) not in returned
    assert str(pads["far"]) not in returned

    # Workspace scope: candidate in ws2 disappears, ws1 neighbours stay.
    scoped = await rag.related_pads(
        rag.RelatedPadsRequest(
            pad_id=str(pads["target"]), workspace_id=ws1),
        user, integration_session,
    )
    assert [r["pad_id"] for r in scoped["related"]] == [
        str(pads["a"]), str(pads["b"])]

    # min_score / top_k still honoured.
    filtered = await rag.related_pads(
        rag.RelatedPadsRequest(
            pad_id=str(pads["target"]), top_k=1, min_score=0.9),
        user, integration_session,
    )
    assert [r["pad_id"] for r in filtered["related"]] == [str(pads["a"])]


@pytest.mark.integration
async def test_related_pads_target_sampling_and_knn_bounds(
    integration_session, monkeypatch
):
    import routers.ai.rag as rag
    from database.models.embedding_model import PadEmbedding
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore

    suffix = uuid4().hex[:8]
    owner, target, candidate = uuid4(), uuid4(), uuid4()
    integration_session.add(UserStore(
        id=owner, username=f"rel-big-{suffix}",
        email=f"rel-big-{suffix}@example.test"))
    for pid, name in [(target, "big target"), (candidate, "match")]:
        integration_session.add(PadStore(
            id=pid, owner_id=owner, display_name=f"{name} {suffix}",
            data={"content": name}, sharing_policy="private",
            whitelist=[], pad_type="document", tags=[]))
    await integration_session.flush()
    # 200 target chunks: only chunk 196 (sampled: stride 4) matches
    # the candidate; the rest point elsewhere.
    await PadEmbedding.upsert_chunks(integration_session, target, [
        (i, f"chunk {i}",
         _vec((0, 1.0)) if i == 196 else _vec((1, 1.0)))
        for i in range(200)
    ])
    await PadEmbedding.upsert_chunks(
        integration_session, candidate, [(0, "match", _vec((0, 1.0)))])
    await integration_session.commit()

    calls = []
    original = PadEmbedding.related_knn

    async def counting(session, owner_id, vector, limit, *,
                       exclude_pad_id, workspace_id=None):
        calls.append(limit)
        return await original(
            session, owner_id, vector, limit,
            exclude_pad_id=exclude_pad_id, workspace_id=workspace_id)

    monkeypatch.setattr(PadEmbedding, "related_knn", counting)
    result = await rag.related_pads(
        rag.RelatedPadsRequest(pad_id=str(target), top_k=10_000),
        SimpleNamespace(id=owner), integration_session,
    )
    # At most 64 target vectors queried, each KNN limit capped.
    assert 0 < len(calls) <= 64
    assert all(limit <= 1000 for limit in calls)
    assert [r["pad_id"] for r in result["related"]] == [str(candidate)]
    assert result["related"][0]["score"] == pytest.approx(1.0, abs=0.002)


@pytest.mark.integration
async def test_related_pads_fallback_when_pgvector_errors(
    integration_session, monkeypatch
):
    import routers.ai.rag as rag
    from database.models.embedding_model import PadEmbedding

    owner, ws1, _ws2, pads = await _fixture(integration_session)

    async def boom(*args, **kwargs):
        raise RuntimeError("pgvector unavailable (simulated)")

    monkeypatch.setattr(PadEmbedding, "related_knn", boom)
    result = await rag.related_pads(
        rag.RelatedPadsRequest(pad_id=str(pads["target"])),
        SimpleNamespace(id=owner), integration_session,
    )
    assert [r["pad_id"] for r in result["related"]] == [
        str(pads["a"]), str(pads["b"]), str(pads["c"])]
    # The streamed fallback keeps the workspace scope and never sees
    # the foreign pad either.
    scoped = await rag.related_pads(
        rag.RelatedPadsRequest(
            pad_id=str(pads["target"]), workspace_id=ws1),
        SimpleNamespace(id=owner), integration_session,
    )
    assert [r["pad_id"] for r in scoped["related"]] == [
        str(pads["a"]), str(pads["b"])]


@pytest.mark.integration
async def test_related_pads_streamed_fallback_batches_and_wrong_dim(
    integration_session, monkeypatch
):
    """KNN error: exact streamed ranking over embedding_vec, batched.

    Chunks indexed with a wrong-dimension vector keep their text with
    embedding_vec NULL: skipped as candidates, and a target made only
    of them is ``not-indexed`` (nothing to compare since #26).
    """
    import routers.ai.rag as rag
    from database.models.embedding_model import PadEmbedding
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore

    suffix = uuid4().hex[:8]
    owner, target, near, far, bad, bad_target = (
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4())
    integration_session.add(UserStore(
        id=owner, username=f"rel-stream-{suffix}",
        email=f"rel-stream-{suffix}@example.test"))
    for pid, name in [(target, "t"), (near, "near"), (far, "far"),
                      (bad, "bad"), (bad_target, "bad target")]:
        integration_session.add(PadStore(
            id=pid, owner_id=owner, display_name=f"rel {name} {suffix}",
            data={"content": name}, sharing_policy="private",
            whitelist=[], pad_type="document", tags=[]))
    await integration_session.flush()
    await PadEmbedding.upsert_chunks(
        integration_session, target, [(0, "t", _vec((0, 1.0)))])
    # > one fallback batch (256) so the server-side cursor pages.
    await PadEmbedding.upsert_chunks(integration_session, near, [
        (i, f"n{i}", _vec((1, 1.0))) for i in range(300)
    ] + [(300, "best", _vec((0, 0.99), (1, 0.01)))])
    await PadEmbedding.upsert_chunks(
        integration_session, far, [(0, "f", _vec((0, 0.8), (1, 0.6)))])
    await PadEmbedding.upsert_chunks(
        integration_session, bad, [(0, "bad", [1.0, 0.0])])
    await PadEmbedding.upsert_chunks(
        integration_session, bad_target, [(0, "bad t", [1.0, 0.0])])
    await integration_session.commit()

    async def boom(*args, **kwargs):
        raise RuntimeError("pgvector unavailable (simulated)")

    monkeypatch.setattr(PadEmbedding, "related_knn", boom)
    result = await rag.related_pads(
        rag.RelatedPadsRequest(pad_id=str(target)),
        SimpleNamespace(id=owner), integration_session,
    )
    assert [r["pad_id"] for r in result["related"]] == [str(near), str(far)]
    assert result["related"][0]["score"] == pytest.approx(1.0, abs=0.002)

    not_indexed = await rag.related_pads(
        rag.RelatedPadsRequest(pad_id=str(bad_target)),
        SimpleNamespace(id=owner), integration_session,
    )
    assert not_indexed == {"related": [], "reason": "not-indexed"}
