#!/usr/bin/env python3
"""Honest Alcove benchmark (issue #70).

One reproducible entry point for the numbers quoted in
docs/BENCHMARK.md. It measures only what can be measured locally,
reusing the existing harnesses instead of duplicating them:

  * bundle / page load   -- sizes of a real `vite build` output
                            (initial assets referenced by index.html,
                            lazy chunks, PWA precache), raw + gzip.
  * search / RAG latency -- production ranking code
                            (services.hybrid_search) over the synthetic
                            rag_eval fixture (#56), scaled x1/x10/x100,
                            plus the fixture's recall@5 / MRR.
  * vault import         -- scripts/benchmark/bench_import.mjs, the
                            production TypeScript transform.
  * canvas               -- scripts/loadtest/bench_canvas_worker.py and
                            bench_canvas.mjs (#55), invoked as-is.
  * offline PWA          -- policy constants parsed from
                            src/frontend/src/lib/offlineCachePolicy.ts
                            and the built service worker; a real
                            offline browser reload is NOT measured
                            headless and is reported as such.

Notion and Obsidian are reported as not_measured, with the reason.
Inventing competitor numbers would defeat the point of this file;
docs/BENCHMARK.md explains what a fair head-to-head would require.

Usage:
    python3 scripts/benchmark/run_benchmark.py [--quick]
        [--dist src/frontend/dist] [--json PATH] [--embedder hashing|ollama]

Only dependency beyond the standard library is numpy (production
score_semantic uses it; the rag-eval CI job installs the same pin).
Without it the search section degrades to not_measured instead of
crashing. The ollama embedder talks to a local Ollama if asked. Node is
used for the import/canvas-frontend sections when found on PATH or
under ~/.local/opt/node-*/bin; those sections degrade to
not_measured, never to invented numbers.
"""

from __future__ import annotations

import argparse
import datetime
import glob
import gzip
import json
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "src" / "backend"
sys.path.insert(0, str(BACKEND))


# ---------------------------------------------------------------- helpers

def percentile(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[idx]


def find_node() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    candidates = sorted(glob.glob(str(Path.home() / ".local/opt/node-*/bin/node")))
    return candidates[-1] if candidates else None


def run_json(cmd: list[str], timeout: int = 600) -> dict | list | None:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True,
                             timeout=timeout, cwd=REPO)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    try:
        return json.loads(out.stdout)
    except json.JSONDecodeError:
        return None


def git_sha() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, cwd=REPO, timeout=10)
        return out.stdout.strip() or "unknown"
    except OSError:
        return "unknown"


def environment(node: str | None) -> dict:
    cpu = "unknown"
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except OSError:
        cpu = platform.processor() or "unknown"
    ram_gib = None
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal"):
                ram_gib = round(int(line.split()[1]) / 1048576, 1)
                break
    except OSError:
        pass
    node_version = None
    if node:
        try:
            node_version = subprocess.run(
                [node, "--version"], capture_output=True, text=True,
                timeout=10).stdout.strip()
        except OSError:
            pass
    return {
        "date_utc": datetime.datetime.now(datetime.timezone.utc)
        .strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": git_sha(),
        "platform": platform.platform(),
        "cpu": cpu,
        "cpu_count": os.cpu_count(),
        "ram_gib": ram_gib,
        "python": platform.python_version(),
        "node": node_version,
    }


# ---------------------------------------------------------------- bundle

def _sizes(path: Path) -> dict:
    raw = path.read_bytes()
    return {"bytes": len(raw), "gzip_bytes": len(gzip.compress(raw, 6))}


def bench_bundle(dist: Path) -> dict:
    index = dist / "index.html"
    if not index.exists():
        return {
            "status": "not_measured",
            "reason": f"no build output at {dist} "
                      "(run `yarn build` in src/frontend first)",
        }
    html = index.read_text(errors="replace")
    initial_refs = sorted(set(re.findall(r'(?:src|href)="/?(assets/[^"]+)"', html)))
    initial = {ref: _sizes(dist / ref) for ref in initial_refs
               if (dist / ref).exists()}
    assets = [p for p in (dist / "assets").rglob("*") if p.is_file()]
    js_css = [p for p in assets if p.suffix in (".js", ".css")]
    largest = sorted(js_css, key=lambda p: p.stat().st_size, reverse=True)[:10]
    sw = dist / "sw.js"
    precache_entries = None
    precache_bytes = None
    if sw.exists():
        urls = re.findall(r'\{url:"([^"]+)"', sw.read_text(errors="replace"))
        precache_entries = len(urls)
        precache_bytes = sum((dist / u).stat().st_size for u in urls if (dist / u).exists())
    fonts = dist / "fonts"
    return {
        "status": "measured",
        "dist": str(dist.relative_to(REPO)) if dist.is_relative_to(REPO) else str(dist),
        "initial_load": {
            "files": initial,
            "bytes": sum(v["bytes"] for v in initial.values()),
            "gzip_bytes": sum(v["gzip_bytes"] for v in initial.values()),
            "note": "assets referenced by index.html (script + modulepreload "
                    "+ stylesheet); excludes API calls, auth redirect and "
                    "lazy chunks. No browser timing is claimed.",
        },
        "all_js_css": {
            "files": len(js_css),
            "bytes": sum(p.stat().st_size for p in js_css),
            "gzip_bytes": sum(len(gzip.compress(p.read_bytes(), 6)) for p in js_css),
        },
        "largest_chunks": [
            {"file": p.name, **_sizes(p)} for p in largest
        ],
        "precache_entries": precache_entries,
        "precache_bytes": precache_bytes,
        "fonts_bytes_excluded_from_precache": (
            sum(p.stat().st_size for p in fonts.rglob("*") if p.is_file())
            if fonts.exists() else 0
        ),
        "dist_total_bytes": sum(p.stat().st_size for p in dist.rglob("*")
                                if p.is_file()),
    }


# ---------------------------------------------------------------- search

def bench_search(quick: bool, embedder_name: str) -> dict:
    from rag_eval.embedders import HashingEmbedder, OllamaEmbedder
    from rag_eval.fixture import load_fixture
    from rag_eval.runner import evaluate
    from services.hybrid_search import (
        PadCandidate, fuse, query_terms, score_lexical, score_semantic,
    )

    try:
        import numpy  # noqa: F401  (score_semantic imports it lazily)
    except ImportError:
        return {"status": "not_measured",
                "reason": "numpy not installed (pip install numpy==2.4.6, "
                          "same pin as the rag-eval CI job)"}
    fixture = load_fixture()
    embedder = (OllamaEmbedder() if embedder_name == "ollama"
                else HashingEmbedder())
    # Hashing cosines are not on the nomic scale the production floor
    # was tuned for; the rag_eval CLI defaults the floor to 0.0 there.
    quality = evaluate(fixture, embedder,
                       semantic_floor=0.0 if embedder_name == "hashing" else None)
    quality = {
        "fixture_pads": quality["pads"],
        "fixture_queries": quality["queries"],
        "embedder": quality["embedder"],
        "embedder_model": quality.get("embedder_model"),
        "modes": {mode: {"recall_at_5": round(m["recall@5"], 3),
                         "mrr": round(m["mrr"], 3)}
                  for mode, m in quality["modes"].items()},
    }

    # Pre-embed the fixture once; scaling replicates pads with distinct
    # ids. Candidate construction and the DB/pgvector fetch production
    # does before ranking are excluded and stated as such.
    chunk_vectors = {
        pad.id: list(zip(pad.chunks, embedder.embed(list(pad.chunks))))
        for pad in fixture.pads
    }
    queries = [q.query for q in fixture.queries]
    query_vectors = {q: embedder.embed([q])[0] for q in queries}

    def candidates(scale: int) -> list[PadCandidate]:
        return [
            PadCandidate(pad_id=f"{pad.id}#{copy}", title=pad.title,
                         folder=pad.folder, tags=list(pad.tags),
                         chunks=list(chunk_vectors[pad.id]))
            for copy in range(scale) for pad in fixture.pads
        ]

    scales = [1] if quick else [1, 10, 100]
    latency = []
    for scale in scales:
        base = candidates(scale)
        for mode in ("lexical", "hybrid"):
            samples_ms = []
            for query in queries:
                for _ in range(3 if scale < 100 else 1):
                    cands = [PadCandidate(pad_id=c.pad_id, title=c.title,
                                          folder=c.folder, tags=list(c.tags),
                                          chunks=list(c.chunks))
                             for c in base]
                    t0 = time.perf_counter()
                    if mode == "lexical":
                        score_lexical(query_terms(query), cands)
                    else:
                        score_lexical(query_terms(query), cands)
                        score_semantic(query_vectors[query], cands)
                        fuse(cands, 5)
                    samples_ms.append((time.perf_counter() - t0) * 1000)
            latency.append({
                "pads": len(base),
                "mode": mode,
                "queries": len(queries),
                "median_ms": statistics.median(samples_ms),
                "p95_ms": percentile(samples_ms, 0.95),
            })
    return {
        "status": "measured",
        "quality": quality,
        "latency": latency,
        "excludes": "candidate loading from PostgreSQL/pgvector, network, "
                    "and (hashing embedder) real embedding inference; "
                    "scaled corpora replicate the 47 fixture pads, so "
                    "they measure ranking cost, not relevance at scale",
    }


# ---------------------------------------------------------------- offline

def bench_offline(dist: Path) -> dict:
    policy = REPO / "src/frontend/src/lib/offlineCachePolicy.ts"
    constants = {}
    if policy.exists():
        text = policy.read_text()
        for name in ("OFFLINE_USER_CACHE_MAX_ENTRIES",
                     "OFFLINE_PAD_CACHE_MAX_ENTRIES",
                     "OFFLINE_CACHE_MAX_AGE_SECONDS"):
            match = re.search(rf"{name} = ([0-9 *]+);", text)
            if match:
                constants[name] = eval(match.group(1), {}, {})  # int literal expr
    return {
        "status": "partially_measured",
        "policy_constants": constants,
        "behaviour_from_code": {
            "shell": "only the index.html shell is precached (Workbox "
                     "generateSW, navigateFallback /index.html, "
                     "/api /auth /ws excluded); lazy editor chunks are "
                     "runtime-cached CacheFirst on first online use",
            "reads": "NetworkFirst, GET 200 only, pad content + 3 shell "
                     "reads, bounded entries/age above, purged on logout",
            "writes": "never cached; blocked client-side while offline "
                      "(no offline edit queue)",
            "fonts": "Excalidraw fonts excluded from precache, "
                     "runtime-cached on first canvas use",
        },
        "not_measured": "real offline reload / time-to-interactive in a "
                        "browser (needs a browser harness; the policy is "
                        "unit-tested in offlineCachePolicy.test.ts)",
        "manifest_present": (dist / "manifest.webmanifest").exists(),
        "service_worker_present": (dist / "sw.js").exists(),
    }


# ---------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true",
                        help="small sizes only (CI advisory run)")
    parser.add_argument("--dist", default=str(REPO / "src/frontend/dist"))
    parser.add_argument("--json", help="write raw results JSON to this path")
    parser.add_argument("--embedder", choices=("hashing", "ollama"),
                        default="hashing")
    args = parser.parse_args(argv)

    node = find_node()
    dist = Path(args.dist)
    results: dict = {
        "benchmark": "alcove-honest-benchmark",
        "issue": 70,
        "environment": environment(node),
        "bundle": bench_bundle(dist),
        "search": bench_search(args.quick, args.embedder),
        "offline_pwa": bench_offline(dist),
        "competitors": {
            "notion": {
                "status": "not_measured",
                "reason": "closed SaaS; no account/workspace available to "
                          "this repo's CI, and load/search numbers would "
                          "depend on their cloud, region and plan. Any "
                          "figure here would be invented.",
            },
            "obsidian": {
                "status": "not_measured",
                "reason": "closed-source desktop app; not installed on the "
                          "benchmark machine and its local-file model is "
                          "not the same workload as a self-hosted web app. "
                          "Any figure here would be invented.",
            },
        },
    }

    if node:
        imp = run_json([node, "scripts/benchmark/bench_import.mjs"]
                       + (["--quick"] if args.quick else []))
        results["vault_import_transform"] = (
            {"status": "measured", **imp,
             "excludes": "file reading, HTTP upload, pad creation in "
                         "PostgreSQL, RAG indexing"}
            if imp else {"status": "not_measured",
                         "reason": "bench_import.mjs failed (Node >= 22.6 "
                                   "required for .ts type stripping)"})
        canvas_fe = run_json([node, "scripts/loadtest/bench_canvas.mjs", "--json"])
    else:
        results["vault_import_transform"] = {
            "status": "not_measured", "reason": "node not found"}
        canvas_fe = None

    if args.quick:
        # Canvas budgets already run as blocking CI jobs (#55); the
        # quick advisory run stays light and says so.
        results["canvas"] = {"status": "not_measured",
                             "reason": "--quick (canvas budgets run in CI)"}
        canvas_be = None
    else:
        canvas_be = run_json([sys.executable,
                              "scripts/loadtest/bench_canvas_worker.py", "--json"])
        results["canvas"] = {
            "status": "measured" if canvas_be else "not_measured",
            "source": "scripts/loadtest/bench_canvas_worker.py + bench_canvas.mjs (#55)",
            "backend_worker": canvas_be,
            "frontend_scans": canvas_fe,
        }

    text = json.dumps(results, indent=2)
    if args.json:
        Path(args.json).write_text(text + "\n")
        print(f"raw results written to {args.json}")
    bundle = results["bundle"]
    if bundle["status"] == "measured":
        print(f"initial load: {bundle['initial_load']['gzip_bytes'] / 1024:.0f} KiB gzip "
              f"({bundle['initial_load']['bytes'] / 1024:.0f} KiB raw), "
              f"precache {bundle['precache_entries']} entries, "
              f"dist {bundle['dist_total_bytes'] / 1048576:.1f} MiB")
    else:
        print(f"bundle: not measured ({bundle['reason']})")
    for row in results["search"].get("latency", []):
        print(f"search {row['mode']} @{row['pads']} pads: "
              f"median {row['median_ms']:.2f} ms, p95 {row['p95_ms']:.2f} ms")
    imp = results["vault_import_transform"]
    if imp["status"] == "measured":
        biggest = imp["markdown_vault"][-1]
        print(f"import transform: {biggest['notes_per_second']:.0f} notes/s "
              f"@ {biggest['notes']} notes (parse/transform only)")
    print("competitors: not measured (see docs/BENCHMARK.md)")
    if not args.json:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
