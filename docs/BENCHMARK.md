# Honest benchmark (issue #70)

What Alcove costs to load, search, import into and reopen offline,
measured locally with scripts in this repo. Weaknesses are stated in
the same tables as the strengths. Notion and Obsidian are **not**
measured here: inventing competitor numbers would defeat the point,
and the last section explains what a fair head-to-head would need.

## Run it yourself

```bash
cd src/frontend && yarn install --frozen-lockfile && yarn build && cd ../..
pip install numpy==2.4.6   # only dependency; same pin as the rag-eval CI job
python3 scripts/benchmark/run_benchmark.py \
    --json docs/benchmarks/results-$(date +%F).json
```

Node >= 22.6 is used for the import transform and frontend canvas
sections when present. Anything that cannot be measured on your
machine (no build, no node, no numpy) is reported as
`not_measured` with a reason in the JSON, never filled in. `--quick`
runs the small sizes only (CI advisory job, about 2 s). The harness
reuses the existing benches instead of duplicating them: RAG ranking
quality and code from `src/backend/rag_eval` (#56), canvas hot paths
from `scripts/loadtest/bench_canvas*.{py,mjs}` (#55), import transform
from the production `src/frontend/src/lib/obsidianImport.ts`.

## Environment of the committed run

Raw data: [benchmarks/results-2026-12-16.json](benchmarks/results-2026-12-16.json)

| | |
|---|---|
| Date | 2026-12-16 00:36 UTC |
| Git | `df506e6` (main) |
| Machine | Intel i9-12900HK, 20 threads, 31 GiB RAM, Linux 6.8 |
| Runtimes | Python 3.12.3 (production image is 3.11), Node v24.22.1 (CI pins 22) |
| Data | Synthetic only: rag_eval fixture, generated vault, generated canvas pads. No production or personal data. |

Single machine, no concurrency, no network in any number below.
Treat the absolutes as one data point; the shapes (what grows
linearly, what is lazy, what is excluded) are the durable part.

## Page load: bundle sizes (no browser timing claimed)

Sizes of a real `vite build`. Bundle rows re-measured 2026-12-19 on
the weight/delay lot (`22b62d0`): lazy i18n locales (only the active
language loads), KaTeX/Mermaid/Monaco split out of `DocumentPad`,
structured pads no longer mounted under the dashboard, origin-side
gzip (precompressed static assets + API JSON), subset Roboto woff2.
Wire figures are the `.gz` siblings the origin now serves directly,
so a self-hosted instance without a compressing proxy gets the same
bytes a CDN would deliver.

| | raw | gzip |
|---|---:|---:|
| App shell (`index` + vendors + CSS + runtime) | ~650 KiB | **~183 KiB** |
| Active locale chunk (fr shown, one of five) | 94 KiB | 32 KiB |
| PWA precache (13 entries, shell only) | **651 KiB** | n/a |
| `DocumentPad` (preview path, no editor) | 76 KiB | 25 KiB |
| Whole `dist/` (incl. `.gz` siblings + Excalidraw fonts) | ~38 MiB | n/a |

Brotli variants (2026-12-20): the build now also emits `.br`
siblings (quality 11, only when smaller than the `.gz` one) and the
origin serves the best variant the client accepts, `index.html`
included. Measured on the production build's own files
(`b653eef`): shell + fr locale + `index.html` 224 675 B gzip ->
194 247 B brotli (-13.5 %, -30 428 B on every cold load without a
compressing edge), Monaco `editor.api` 702 900 B -> 553 505 B
(-21 %, -149 395 B the first time a document is edited),
`DocumentPad` -11 %, `CanvasView` -11 %. Behind Cloudflare the edge
already brotlis, so the hosted gain is mostly the self-hosted
install model; the cost is build time (quality 11 once) and the
`.br` siblings' disk in the image. API JSON stays gzip.

Before this lot (prod `beb3af3`, measured 2026-12-19): initial wire
343 184 B with all five locales inside a 686 KiB `index`, precache
1 095 KiB, `DocumentPad` 588 KiB raw carrying KaTeX, Mermaid and
Monaco imports, and no compression at the origin at all (a
self-hosted shell was ~1.05 MiB raw). Landing on the dashboard also
mounted the selected document pad underneath it, downloading Monaco
(703 KiB gzip) before anything was opened; measured cold dashboard
wire on an isolated instance dropped from 1 109 KiB to 283 KiB
(including the 55 KiB Roboto subset on a system without Roboto;
Mac/Windows/iOS use system fonts and skip it).

Largest chunks remain lazy and honest: Monaco `editor.api`
2.63 MiB (687 KiB gzip) loads only when a document is edited,
Excalidraw only for a canvas, KaTeX (76 KiB gzip) only when the
document contains math, Mermaid only when it contains a diagram.
Hovering a dashboard card prefetches that pad type's chunk once.
Lazy chunks and Excalidraw fonts enter bounded CacheFirst runtime
caches when first loaded online. No time-to-interactive is claimed:
that needs a browser harness on defined hardware and network,
which this repo does not have yet.

## Search / RAG latency and quality

Production ranking code (`services/hybrid_search.py`) over the
synthetic rag_eval fixture (47 pads, 50 labelled queries), replicated
x10/x100 for cost scaling. Median / p95 per query. Excludes loading
candidates from PostgreSQL and, with the default hashing embedder,
real embedding inference. `--embedder ollama` measures with the
production model instead.

| pads | lexical median | lexical p95 | hybrid median | hybrid p95 |
|---:|---:|---:|---:|---:|
| 47 | 0.32 ms | 0.43 ms | 0.77 ms | 0.94 ms |
| 470 | 2.52 ms | 3.69 ms | 6.07 ms | 7.67 ms |
| 4 700 | 25.5 ms | 38.4 ms | **115.8 ms** | 128.4 ms |

Quality on the fixture (hashing embedder, a vocabulary proxy, not
the production embedding model; see [RAG_EVAL.md](RAG_EVAL.md)):

| mode | recall@5 | MRR |
|---|---:|---:|
| lexical | 0.920 | 0.910 |
| semantic | 0.717 | 0.651 |
| hybrid | 0.913 | 0.910 |

(An earlier revision of this table showed hybrid 0.920: the benchmark
script applied the production semantic floor to hashing cosines,
which are not on the nomic scale. The script now uses floor 0.0 for
the hashing embedder, matching the rag_eval CLI and the committed
baseline.)

With the production embedding model instead (nomic-embed-text,
2026-12-16, same fixture, production weight/floor; full method and
sweeps in [RAG_EVAL.md](RAG_EVAL.md)):

| mode | recall@5 | MRR |
|---|---:|---:|
| lexical | 0.920 | 0.910 |
| semantic | 0.790 | 0.657 |
| hybrid | **0.973** | **0.932** |

Weaknesses, plainly:

- Ranking cost is **linear in workspace size**. MCP `search_pads`
  loads every readable pad and its indexed chunk text
  (`_search_candidates` in `routers/mcp_router.py`) and scores them
  in Python. pgvector accelerates the semantic half (top 200 chunks)
  in production, but the lexical half still scans the whole
  workspace, and the no-pgvector fallback pays the full hybrid
  numbers above. There is no candidate pre-filter yet.
- The numbers above exclude the database fetch and the Ollama
  embedding call, so end-to-end search latency is higher and
  currently unmeasured.
- Paraphrase queries (no shared vocabulary with the pad) were the
  known quality hole: recall@5 0.67 in that category with the
  hashing proxy. The production embedder does do better — 0.917
  hybrid on the same fixture (2026-12-16, see above) — but the
  fixture is small and now nearly saturated, so quality at
  realistic workspace scale remains unmeasured.

## Vault import speed (transform only)

Production TypeScript transform on a deterministic synthetic vault
(frontmatter, wikilinks, Notion relative links, about 2 KiB per note)
and Notion-style CSV databases. Medians.

| input | median | throughput |
|---|---:|---:|
| 100 notes | 1.6 ms | 61 900 notes/s |
| 1 000 notes | 13.4 ms | 74 900 notes/s |
| 5 000 notes | 62.6 ms | 79 900 notes/s |
| CSV 1 000 rows | 1.8 ms | 543 500 rows/s |
| CSV 10 000 rows | 22.9 ms | 437 100 rows/s |
| Import planning, 2 000 files | 1.5 ms | n/a |

Plainly: parsing and transforming is **not** the bottleneck and
never was. This excludes file reading, the HTTP upload, one pad
creation per note in PostgreSQL, and RAG indexing, which is where
real import time goes and which this benchmark does not measure
end to end. Attachment files referenced by notes are not imported
yet; embeds become Markdown references. Do not quote the
notes/second figure as import speed.

## Canvas on very large pads

Reused from #55, details and mitigations in
[CANVAS_PERFORMANCE.md](CANVAS_PERFORMANCE.md). Backend worker cost
per realtime message is O(pad): it loads and rewrites the full pad
JSON in cache for every `scene_update`.

| elements | payload | cache dumps | cache loads | reconcile (1-el diff) |
|---:|---:|---:|---:|---:|
| 1 000 | 0.50 MiB | 1.9 ms | 2.2 ms | 0.13 ms |
| 5 000 | 2.49 MiB | 8.8 ms | 10.6 ms | 0.79 ms |
| 10 000 | 4.99 MiB | 17.9 ms | 23.7 ms | 1.53 ms |

Broadcast coalescing caps the message rate (5 updates/s at 10k
elements) so a drag no longer asks the worker for more than a core,
but the per-message full-pad cost and the 5 MiB initial scene
transfer remain. Render/pan/zoom frame rate inside the Excalidraw
fork is not measured headless.

## Offline PWA behaviour

From the code (`src/frontend/src/lib/offlineCachePolicy.ts`, Workbox
config in `vite.config.mts`), unit-tested, with a built `sw.js` and
manifest verified present. A real offline browser reload was
verified manually on 2026-12-16 (headless Chromium against a
disposable dev-mode stack, dummy user): shell reloads offline, a
previously opened document pad stays readable (editor chunks from
the runtime asset cache, content from the pad cache), an offline
edit shows Modified/Retry and does not reach the server until
reconnect. That run is a one-off proof, not a harness in this repo.

- Shell: precached (18 entries, 977 KiB), SPA routes fall back to
  it; `/api`, `/auth`, `/ws` never do.
- Lazy chunks/fonts: not precached; bounded CacheFirst runtime
  caches (600 hashed `/assets/*` entries, 300 `/fonts/*` subsets,
  30 days) filled on first online use.
- Reads: NetworkFirst, GET 200 only. At most **60 pad reads** and
  4 shell reads cached, **7 days** max age, purged on logout.
- Writes: never cached and **blocked client-side while offline**.
  There is no offline edit queue; offline Alcove is read-only, and
  only for pads already opened. The editor keeps its local draft
  and retries on reconnect.
- Excalidraw fonts (12.5 MiB) are excluded from the precache and
  runtime-cached on first canvas use, so a first offline canvas
  open may still lack them.

## Not measured: Notion and Obsidian

| | status | why |
|---|---|---|
| Notion | not measured | Closed SaaS. No account or workspace is available to this repo, and load/search latency would measure their cloud, region and plan as much as the product. |
| Obsidian | not measured | Closed-source desktop app, not installed on the benchmark machine, and its local-file model is a different workload from a self-hosted web app. |

A fair head-to-head would need, for each product: the same corpus
imported, the same machine and network, a defined cold/warm cache
protocol, scripted timings (not stopwatch), and the raw data
published next to the claims. Until someone runs that, the
[README comparison](../README.md#how-it-compares) stays qualitative
and this page only vouches for Alcove's own numbers, including the
bad ones above.
