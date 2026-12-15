# Canvas performance on very large pads (issue #55)

Measured budget for pads with thousands of elements, what was fixed, and
what still limits us. The Excalidraw fork (`@atyrode/excalidraw`) has no
in-repo patch (issue #28), so everything here is Alcove code *around* the
canvas: collab broadcast/reconcile, React chrome, and the backend canvas
worker.

## How to measure

Two dependency-free harnesses generate synthetic pads (1k / 5k / 10k
rectangle elements with the full field set Excalidraw persists) and time
the hot paths. Medians, after warmup:

```sh
node    scripts/loadtest/bench_canvas.mjs          # frontend scans/serialization
python3 scripts/loadtest/bench_canvas_worker.py    # backend reconcile + cache JSON
```

Both accept `--check` (fail when a median beats its budget by >20%) and
`--json`. CI runs both `--check` modes. Budgets are deliberately loose
(4–10× the numbers below): they catch order-of-magnitude regressions on
noisy shared runners, they do not grade hardware.

**Not measured headless:** render/pan/zoom frame rate inside the fork.
That needs a real browser with a real GPU/canvas; the numbers below cover
load/serialize/reconcile/broadcast, which is where Alcove code spends its
time. Pan/zoom itself is fork territory.

## Findings (2026-12-15, node-01, before this change)

Payloads: a full scene is **0.46 MB @1k, 2.30 MB @5k, 4.60 MB @10k**
elements; a 1-element diff is **~0.53 KB** at every size. Incremental
broadcast already existed and was not the problem.

Frontend scans per `onChange` frame were all sub-millisecond (scene
version sum 0.02 ms @5k / 0.05 ms @10k; diff filter 0.08/0.22 ms), with
two exceptions worth fixing: `RulerPanel` filtered the scene with
`Array.includes` in the loop (0.49 ms @5k, 1.04 ms @10k) **and** called
`setState` on every frame, and `App.tsx` filtered the whole scene plus
`setState` per frame for the canvas-empty check.

The real cost was the **message rate × backend per-message cost**:

| elements | worker reconcile (1-el diff) | cache JSON dumps | cache JSON loads | per message | 60 msg/s drag |
|---------:|-----------------------------:|-----------------:|-----------------:|------------:|--------------:|
| 1k       | 0.11 ms | 1.72 ms  | 2.07 ms  | ~3.9 ms  | 249 ms CPU/s |
| 5k       | 0.87 ms | 8.54 ms  | 10.63 ms | ~20 ms   | **1 570 ms CPU/s** |
| 10k      | 1.77 ms | 17.13 ms | 23.11 ms | ~42 ms   | **2 725 ms CPU/s** |

Every realtime `scene_update` makes the worker load the pad (Redis hash →
`json.loads` of the full pad), reconcile, and rewrite the cache
(`json.dumps` of the full pad). A drag fires `onChange` at pointer rate
and Alcove broadcast **every** frame, so at 5k+ elements one user
dragging asked the worker for more CPU than one core provides; the Redis
stream backlog grew faster than it drained, and every peer also paid a
reconcile + scene update per frame. `appstate_update` (pan/zoom, 500 ms
debounce) paid the same full-pad read/rewrite even when nothing changed.

Initial load: `SCENE_INIT` carries the full scene (4.6 MB @10k,
~10 ms `JSON.parse` on the peer, plus fork `restoreElements`), and the
REST pad-content fetch loads the same scene a second time. That double
load is pre-existing behaviour with auth/offline implications; it is
documented here as a known cost, not changed in this lot.

## Fixes

1. **Adaptive broadcast coalescing** (`lib/collab/broadcastThrottle.ts`,
   wired in `Collab.tsx`). Scene broadcasts are leading+trailing
   throttled at an interval scaled to pad size: 50 ms up to 1k elements,
   100 ms @5k, 200 ms @10k, capped at 250 ms. The trailing call re-reads
   the scene, so no edit is lost; pointer-up, pad switch and unmount
   flush immediately. Pointer positions keep their separate 30 ms path,
   so collaborators still see smooth cursors. Resulting worker load per
   drag second (derived from the per-message medians above):
   **~78 ms @1k, ~200 ms @5k, ~210 ms @10k** — versus 249 / 1 570 /
   2 725 ms before. Peers get 20/10/5 element updates per second instead
   of up to 60.
2. **Pure, testable reconcile** (`workers/canvas_reconcile.py`, extracted
   from the worker). Merge by id position; the full fractional-index
   sort only runs when an element is new, changed index, or the stored
   list was out of order; change detection avoids deep dict comparison
   except in the equal-version/equal-nonce case. Honest note: this alone
   barely moves the median (reconcile was never the dominant term) — its
   value is the unit tests pinning the merge rule and the bench importing
   the real code. Semantics are unchanged, including duplicate-id
   handling.
3. **Skip no-op cache rewrites.** `appstate_update` with an identical
   appState no longer rewrites the full pad cache; scene updates already
   skipped the rewrite when reconcile reported no change.
4. **Compact cache JSON.** `Pad.cache()` uses compact separators:
   −10.5% bytes on the blob rewritten per message (2.61 MB → 2.34 MB
   @5k), same parse behaviour everywhere.
5. **React chrome stops churning per frame.** `RulerPanel` bails out
   without `setState` when selection/bounds are unchanged and uses a
   `Set` lookup (0.49 → 0.09 ms @5k, 1.04 → 0.20 ms @10k) plus a
   single-pass bounds loop (the old `Math.min(...spread)` could overflow
   the stack on a huge selection). The canvas-empty check uses `some`
   (early exit, ~0 ms) and only sets state when emptiness flips.
6. **No full-payload console logging.** `Portal` logged every outgoing
   scene payload object; it now logs type + element count.

## Limits and recommended pad size

- **Per-message backend cost is still O(pad size)** (~20 ms @5k,
  ~42 ms @10k) because the worker loads and rewrites the whole pad JSON
  per message. The throttle makes the rate sustainable; it does not make
  a single message cheap. The structural fix — worker-held in-memory pad
  state with debounced cache writes, or a delta-shaped cache — touches
  persistence/concurrency semantics (REST writes, multi-process worker
  ownership) and deserves its own lot with its own data-loss analysis.
- **Load is O(pad size) twice** (REST content + `SCENE_INIT`, ~4.6 MB
  each @10k) plus fork-side restore/render, which we cannot patch
  in-repo (issue #28).
- **Recommended comfortable size: up to ~5k elements** for realtime
  collaboration; 10k remains usable (5 peer updates/s during drags,
  ~0.2 s worker CPU per drag second) but load and save pauses grow
  linearly. Beyond ~10k, expect multi-second initial loads on slow
  links and treat the pad as archive-grade: split it.
- Deleted elements are never garbage-collected from the scene, so a pad
  that once held 10k elements keeps paying for them. A tombstone GC is
  future work and must be coordinated across peers before it is safe.
