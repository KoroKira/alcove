"""Synthetic bench for sourced Cmd+K answers (#467).

Composition is fed candidate sets bounded upstream (lexical RAG:
500 chunks / 50 pads; attachments: 6 terms x 8 hits), so it must
stay flat whatever the library size. This bench also feeds it a
pathological 100,000-candidate set (100k synthetic pads all
matching) to prove the bounded nlargest keeps latency and payload
capped even if an upstream bound ever regresses.

    python3 scripts/benchmark/bench_sourced_answer.py
"""
import json
import statistics
import sys
import time
from pathlib import Path
from uuid import uuid4

BACKEND = Path(__file__).resolve().parents[2] / "src" / "backend"
sys.path.insert(0, str(BACKEND))

from services.sourced_answer import compose_answer  # noqa: E402

TERMS = {"portail": ("portail",), "code": ("code",)}


def bench(label, hits, runs=30):
    times = []
    out = None
    for _ in range(runs):
        start = time.perf_counter()
        out = compose_answer("code du portail ?", TERMS, hits, [])
        times.append((time.perf_counter() - start) * 1000)
    payload = len(json.dumps(out).encode())
    print(f"{label}: candidates={len(hits)} citations={len(out['citations'])} "
          f"payload={payload}B p50={statistics.median(times):.2f}ms "
          f"p95={sorted(times)[int(len(times) * 0.95) - 1]:.2f}ms")


def main():
    realistic = [{"pad_id": str(uuid4()), "pad_name": f"Pad {i}",
                  "chunk_text": "Le code du portail est dans ce pad. " * 8,
                  "score": 1.0} for i in range(50)]
    bench("bounded upstream (50 pads)", realistic)
    pathological = [{"pad_id": str(uuid4()), "pad_name": f"Pad {i}",
                     "chunk_text": "Le code du portail est dans ce pad. " * 8,
                     "score": 0.5 + (i % 50) / 100} for i in range(100_000)]
    bench("pathological 100k synthetic pads", pathological, runs=10)


if __name__ == "__main__":
    main()
