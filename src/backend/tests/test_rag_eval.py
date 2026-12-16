"""RAG eval harness (#56): metrics, fixture, runner, CLI, baseline guard."""
import json
import math

import pytest

from rag_eval.__main__ import DEFAULT_BASELINE, main
from rag_eval.embedders import HashingEmbedder
from rag_eval.fixture import load_fixture, parse_fixture
from rag_eval.metrics import mean, recall_at_k, reciprocal_rank
from rag_eval.runner import evaluate, sweep_lexical_weight


# ── metrics ──────────────────────────────────────────────────────────────

def test_recall_at_k():
    assert recall_at_k(["a", "b", "c"], ["b"], 5) == 1.0
    assert recall_at_k(["a", "b", "c"], ["b", "z"], 5) == 0.5
    assert recall_at_k(["a", "b", "c"], ["c"], 2) == 0.0
    assert recall_at_k([], ["a"], 5) == 0.0
    with pytest.raises(ValueError):
        recall_at_k(["a"], [], 5)
    with pytest.raises(ValueError):
        recall_at_k(["a"], ["a"], 0)


def test_reciprocal_rank():
    assert reciprocal_rank(["a", "b"], ["a"]) == 1.0
    assert reciprocal_rank(["a", "b"], ["b"]) == 0.5
    assert reciprocal_rank(["a", "b"], ["z"]) == 0.0
    assert reciprocal_rank([], ["a"]) == 0.0
    with pytest.raises(ValueError):
        reciprocal_rank(["a"], [])


def test_mean():
    assert mean([1.0, 0.5]) == 0.75
    assert mean([]) == 0.0


# ── embedder ─────────────────────────────────────────────────────────────

def test_hashing_embedder_is_deterministic_and_normalised():
    emb = HashingEmbedder()
    a, b = emb.embed_one("soudure aluminium"), emb.embed_one("soudure aluminium")
    assert a == b
    assert math.isclose(math.sqrt(sum(v * v for v in a)), 1.0, abs_tol=1e-9)
    assert emb.embed_one("") == [0.0] * emb.dim


def test_hashing_embedder_similar_texts_score_higher():
    emb = HashingEmbedder()
    def cos(x, y):
        vx, vy = emb.embed_one(x), emb.embed_one(y)
        return sum(p * q for p, q in zip(vx, vy))
    assert cos("souder aluminium argon", "soudure aluminium tungstène") > \
        cos("souder aluminium argon", "pain levain farine")


# ── fixture ──────────────────────────────────────────────────────────────

def test_committed_fixture_shape():
    fixture = load_fixture()
    assert len(fixture.queries) >= 50
    assert len(fixture.pads) >= 40
    assert all(q.expected for q in fixture.queries)
    assert {q.category for q in fixture.queries} >= {
        "exact-title", "keyword", "paraphrase", "accentless", "bulk-trap"}


def test_parse_fixture_rejects_bad_references():
    base = {"version": 1,
            "pads": [{"id": "a", "title": "A", "chunks": ["x"]}],
            "queries": [{"id": "q1", "query": "x", "expected": ["a"]}]}
    assert parse_fixture(base).queries[0].expected == ("a",)
    bad = json.loads(json.dumps(base))
    bad["queries"][0]["expected"] = ["missing"]
    with pytest.raises(ValueError, match="unknown pads"):
        parse_fixture(bad)
    dup = json.loads(json.dumps(base))
    dup["pads"].append({"id": "a", "title": "A2", "chunks": []})
    with pytest.raises(ValueError, match="duplicate pad"):
        parse_fixture(dup)


# ── runner ───────────────────────────────────────────────────────────────

TINY = {
    "version": 1,
    "pads": [
        {"id": "pain", "title": "Pain au levain", "tags": ["levain"],
         "chunks": ["farine eau sel fermentation lente"]},
        {"id": "velo", "title": "Entretien vélo", "tags": ["velo"],
         "chunks": ["chaîne freins pneus pression"]},
        {"id": "manuel", "title": "FM 1 — Field Manual", "folder": "Vault",
         "tags": ["field-manual-vault"],
         "chunks": ["generic maintenance procedures calibration repair"]},
    ],
    "queries": [
        {"id": "q1", "query": "pain levain", "expected": ["pain"], "category": "exact-title"},
        {"id": "q2", "query": "chaîne freins", "expected": ["velo"], "category": "keyword"},
    ],
}


def test_runner_modes_on_tiny_fixture():
    result = evaluate(parse_fixture(TINY), HashingEmbedder(), semantic_floor=0.0)
    assert result["queries"] == 2 and result["pads"] == 3
    for mode in ("lexical", "hybrid"):
        assert result["modes"][mode]["recall@5"] == 1.0
        assert result["modes"][mode]["mrr"] == 1.0
    assert result["modes"]["lexical"]["per_query"][0]["ranked"][0] == "pain"
    assert result["modes"]["hybrid"]["by_category"]["keyword"]["queries"] == 1


def test_runner_rejects_unknown_mode():
    with pytest.raises(ValueError, match="unknown mode"):
        evaluate(parse_fixture(TINY), HashingEmbedder(), modes=("nope",))


def test_weight_sweep_covers_extremes():
    rows = sweep_lexical_weight(parse_fixture(TINY), HashingEmbedder(),
                                weights=(0.0, 0.6, 1.0), semantic_floor=0.0)
    assert [r["lexical_weight"] for r in rows] == [0.0, 0.6, 1.0]
    assert all(0.0 <= r["recall@5"] <= 1.0 for r in rows)
    with pytest.raises(ValueError):
        sweep_lexical_weight(parse_fixture(TINY), HashingEmbedder(), weights=(1.5,))


def test_fusion_params_are_restored_after_sweep():
    from services import hybrid_search
    before = (hybrid_search.LEXICAL_WEIGHT, hybrid_search.SEMANTIC_WEIGHT,
              hybrid_search.SEMANTIC_FLOOR)
    sweep_lexical_weight(parse_fixture(TINY), HashingEmbedder(),
                         weights=(0.1,), semantic_floor=0.0)
    assert (hybrid_search.LEXICAL_WEIGHT, hybrid_search.SEMANTIC_WEIGHT,
            hybrid_search.SEMANTIC_FLOOR) == before


# ── committed fixture end-to-end + baseline guard ────────────────────────

def test_committed_fixture_hybrid_sanity_floor():
    result = evaluate(load_fixture(), HashingEmbedder(), semantic_floor=0.0)
    hybrid = result["modes"]["hybrid"]
    # Floor well below the committed baseline: catches a broken harness or
    # ranking, not ordinary tuning movement (that is the baseline's job).
    assert hybrid["recall@5"] >= 0.85
    assert hybrid["mrr"] >= 0.85
    # The bulk-import manuals must not win the trap queries.
    traps = [q for q in hybrid["per_query"] if q["category"] == "bulk-trap"]
    assert mean(q["recall"] for q in traps) == 1.0


def test_committed_baseline_matches_fixture_and_holds():
    baseline = json.loads(DEFAULT_BASELINE.read_text(encoding="utf-8"))
    fixture = load_fixture()
    assert baseline["queries"] == len(fixture.queries)
    assert baseline["embedder"] == "hashing"
    result = evaluate(fixture, HashingEmbedder(), semantic_floor=0.0)
    for metric in ("recall@5", "mrr"):
        assert result["modes"]["hybrid"][metric] >= \
            baseline["modes"]["hybrid"][metric] - 0.02


def test_evaluate_records_embedder_model():
    class FakeOllama:
        name = "ollama"
        model = "nomic-embed-text"

        def embed(self, texts):
            return HashingEmbedder().embed(texts)

    result = evaluate(load_fixture(), FakeOllama(), modes=("hybrid",))
    assert result["embedder"] == "ollama"
    assert result["embedder_model"] == "nomic-embed-text"
    proxy = evaluate(load_fixture(), HashingEmbedder(), modes=("hybrid",),
                     semantic_floor=0.0)
    assert proxy["embedder_model"] is None


# ── CLI ──────────────────────────────────────────────────────────────────

def test_cli_writes_json_and_checks_baseline(tmp_path, capsys):
    out = tmp_path / "results.json"
    assert main(["--json", str(out), "--check-baseline"]) == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert set(payload["modes"]) == {"lexical", "semantic", "hybrid"}
    assert payload["lexical_weight_sweep"]
    assert "recall@5" in capsys.readouterr().out
