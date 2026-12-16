"""CLI: python -m rag_eval [--embedder hashing|ollama] [--json out.json]

Run from src/backend. Defaults are CI-safe (deterministic hashing
embedder, no services). With --embedder ollama the fixture is embedded by
the production model through a local Ollama. See docs/RAG_EVAL.md.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import sys
from pathlib import Path

from services import hybrid_search

from .embedders import HashingEmbedder, OllamaEmbedder
from .fixture import DEFAULT_FIXTURE, load_fixture
from .runner import MODES, evaluate, sweep_lexical_weight

DEFAULT_BASELINE = DEFAULT_FIXTURE.parent / "rag_eval_baseline.json"


def _summary(result: dict, sweep: list[dict] | None, fixture_path: Path) -> dict:
    """Baseline-shaped summary: headline metrics, no per-query detail."""
    top_k = result["top_k"]
    return {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "fixture": fixture_path.name,
        "fixture_sha256": hashlib.sha256(fixture_path.read_bytes()).hexdigest(),
        "fixture_version": result["fixture_version"],
        "pads": result["pads"],
        "queries": result["queries"],
        "embedder": result["embedder"],
        "embedder_model": result.get("embedder_model"),
        "top_k": top_k,
        "production_fusion": {
            "lexical_weight": hybrid_search.LEXICAL_WEIGHT,
            "semantic_weight": hybrid_search.SEMANTIC_WEIGHT,
            "semantic_floor": hybrid_search.SEMANTIC_FLOOR,
        },
        "modes": {
            mode: {f"recall@{top_k}": data[f"recall@{top_k}"], "mrr": data["mrr"],
                   "by_category": data["by_category"]}
            for mode, data in result["modes"].items()
        },
        "lexical_weight_sweep": sweep or [],
    }


def _print_table(result: dict, sweep: list[dict] | None) -> None:
    top_k = result["top_k"]
    print(f"RAG eval — {result['queries']} queries, {result['pads']} pads, "
          f"embedder={result['embedder']}, top_k={top_k}")
    print(f"{'mode':<10} {f'recall@{top_k}':>9} {'mrr':>7}")
    for mode in MODES:
        if mode in result["modes"]:
            data = result["modes"][mode]
            print(f"{mode:<10} {data[f'recall@{top_k}']:>9.3f} {data['mrr']:>7.3f}")
    if sweep:
        print("\nlexical weight sweep (hybrid):")
        print(f"{'w_lex':>6} {f'recall@{top_k}':>9} {'mrr':>7}")
        for row in sweep:
            marker = "  <- production" if row["lexical_weight"] == hybrid_search.LEXICAL_WEIGHT else ""
            print(f"{row['lexical_weight']:>6.1f} {row[f'recall@{top_k}']:>9.3f} "
                  f"{row['mrr']:>7.3f}{marker}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rag_eval", description=__doc__)
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--embedder", choices=("hashing", "ollama"), default="hashing",
                        help="hashing = deterministic CI proxy; ollama = production model")
    parser.add_argument("--ollama-url", default=os.getenv("OLLAMA_URL", "http://localhost:11434"))
    parser.add_argument("--model", default=os.getenv("EMBEDDING_MODEL", "nomic-embed-text"))
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--semantic-floor", type=float, default=None,
                        help="hybrid floor override (default: production floor for "
                             "ollama, 0.0 for the hashing proxy whose cosines are "
                             "not on the nomic scale the floor was tuned for)")
    parser.add_argument("--no-sweep", action="store_true", help="skip the fusion weight sweep")
    parser.add_argument("--json", type=Path, default=None,
                        help="write full results (incl. per-query) to this path")
    parser.add_argument("--write-baseline", type=Path, nargs="?", const=DEFAULT_BASELINE,
                        default=None, help="write the summary baseline JSON (default path if bare)")
    parser.add_argument("--check-baseline", type=Path, nargs="?", const=DEFAULT_BASELINE,
                        default=None,
                        help="fail if hybrid recall/mrr dropped >0.02 vs this baseline")
    args = parser.parse_args(argv)

    fixture = load_fixture(args.fixture)
    embedder = (HashingEmbedder() if args.embedder == "hashing"
                else OllamaEmbedder(url=args.ollama_url, model=args.model))
    floor = args.semantic_floor
    if floor is None and args.embedder == "hashing":
        floor = 0.0

    result = evaluate(fixture, embedder, top_k=args.top_k, semantic_floor=floor)
    sweep = None if args.no_sweep else sweep_lexical_weight(
        fixture, embedder, top_k=args.top_k, semantic_floor=floor)
    _print_table(result, sweep)

    if args.json:
        payload = dict(result)
        payload["lexical_weight_sweep"] = sweep or []
        args.json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8")
        print(f"\nwrote {args.json}")
    if args.write_baseline:
        summary = _summary(result, sweep, args.fixture)
        args.write_baseline.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote baseline {args.write_baseline}")
    if args.check_baseline:
        baseline = json.loads(args.check_baseline.read_text(encoding="utf-8"))
        top_k = args.top_k
        failures = []
        for metric in (f"recall@{top_k}", "mrr"):
            before = baseline["modes"]["hybrid"][metric]
            now = result["modes"]["hybrid"][metric]
            if now < before - 0.02:
                failures.append(f"hybrid {metric}: {now:.3f} < baseline {before:.3f} - 0.02")
        if failures:
            print("\nBASELINE REGRESSION:", *failures, sep="\n  ", file=sys.stderr)
            return 1
        print("\nbaseline check OK (hybrid within 0.02 of baseline)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
