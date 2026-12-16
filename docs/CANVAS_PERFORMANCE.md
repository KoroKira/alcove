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

## Structural lot: worker-held state (issue #55, 2026-12-16)

Broadcasts were already element diffs; the remaining O(pad) cost was
the worker reloading the whole pad (DB row + Redis hash +
`json.loads`) and rewriting the whole cache blob (`json.dumps`) per
message — and since the schema hardening (#27) also walking the full
scene through `enforce_pad_data` per message (measured in the prod
image: **3.1 ms @1k, 17.0 ms @5k, 34.4 ms @10k** on top of the
~20/42 ms above). The worker now holds the pad in memory while it
processes its stream:

- Per message: one `hmget` of two small cache fields
  (`updated_at`, `canvas_rev`) as a freshness token, then the diff
  applies in place through an `ElementIndex` (id→position map built
  once) in O(diff). New elements / reorders fall back to the full
  reconcile and rebuild the index. The full schema walk is skipped
  only on this fast path, where it is provably redundant: the
  candidate differs from the stored payload solely by JSON-decoded
  element dicts, which cannot introduce a canvas envelope deviation
  that was not already stored; files changes and malformed envelopes
  keep the exact legacy `enforce_pad_data` path.
- Cache writes are debounced (1 s) and conditional: a Lua script
  writes only if `(updated_at, canvas_rev)` still match what the
  state last saw, bumping `canvas_rev` atomically. Every non-worker
  writer bumps `updated_at` and/or invalidates the cache, so a token
  mismatch (external REST write, metadata change, peer process
  flush) drops the in-memory state and reloads — the same outcome
  the old per-message load observed. Flush also happens on periodic
  DB save, disconnect save, graceful stop, and before `SCENE_INIT`
  is built for a joining client, so joiners never get a scene older
  than the debounce window. A plain REST read can be ≤1 s stale.
- Data-loss delta: a process crash loses at most the 1 s debounce
  window of diffs peers have not re-sent (previously diffs sat in
  Redis between DB saves). DB cadence is unchanged (30 s /
  disconnect / stop); non-graceful stop still persists nothing.

Measured on node-01, same harness (`drag60` = 60 messages back to
back; `drag60-deb` = 60 indexed applies + one flush dumps, excluding
the small-field Redis round trips):

| elements | recon-inc (old) | recon-idx (new) | drag60 (old) | drag60-deb (new) |
|---------:|----------------:|----------------:|-------------:|-----------------:|
| 1k       | 0.13 ms | 0.001 ms | 356 ms | 2 ms |
| 5k       | 0.90 ms | 0.001 ms | 1 386 ms | 10 ms |
| 10k      | 1.52 ms | 0.001 ms | 3 034 ms | 25 ms |

At the throttled broadcast rates (20/10/5 msg/s) the worker CPU per
drag second drops from ~200 ms @5k/~210 ms @10k (throttle only,
before the #27 validation walk) to roughly one flush dumps per
second: ~9 ms @5k, ~19 ms @10k. State is dropped after 10 min idle
or on stop, bounding RAM to actively-collaborated pads.

## Limits and recommended pad size

- **Per-message backend cost is now O(diff)** for the common drag
  case; the remaining O(pad) costs are initial load, the 1 s flush
  dumps, the 30 s DB save, and full resyncs (new element / reorder /
  reconnect `SCENE_INIT`).
- **Load is O(pad size) twice** (REST content + `SCENE_INIT`, ~4.6 MB
  each @10k) plus fork-side restore/render, which we cannot patch
  in-repo (issue #28).
- **Recommended comfortable size: up to ~5k elements** for realtime
  collaboration; 10k remains usable (5 peer updates/s during drags)
  but load and save pauses grow linearly. Beyond ~10k, expect
  multi-second initial loads on slow links and treat the pad as
  archive-grade: split it.
- Deleted elements are never garbage-collected from the scene, so a pad
  that once held 10k elements keeps paying for them. A tombstone GC is
  future work and must be coordinated across peers before it is safe.

## Lazy-loading Excalidraw (issue #34, 2026-12-15)

Decision: **lazy-load**. The canvas subtree (`Excalidraw`, `MainMenu`,
`MainMenuConfig`, `Collab`, the embeddable renderer and the fork's CSS)
moved from `App.tsx`/`index.tsx` into `src/ui/CanvasView.tsx`, fetched
via dynamic `import()` only when a canvas is actually on screen
(authenticated, dashboard closed, canvas pad selected, or split view).
Once loaded it stays mounted, so returning from the dashboard keeps the
scene and the collab socket alive. The sign-in gate no longer uses
Excalidraw's `Dialog`, so a signed-out visitor never downloads the fork
to see the login button.

Measured on node-01 (`yarn build`, gzip level 9, "initial" = every
JS/CSS referenced by `dist/index.html`, i.e. script + modulepreload +
stylesheet):

| | before | after |
|---|---:|---:|
| initial payload, raw | 5,285,321 B | 893,550 B |
| initial payload, gzip | 1,745,515 B | 276,205 B (−84%) |
| Excalidraw JS in initial | 4,081,446 B (1,404,813 gzip) | 0 |
| Excalidraw CSS in initial | 142,763 B (22,228 gzip) | 0 (lazy, 160,107 B with CanvasView styles) |
| canvas lazy payload | — (was initial) | ~3.62 MB raw / ~1.29 MB gzip, fr/en locales only |

First paint on the dashboard (the default landing), document/kanban/
gantt/database pads, settings and the sign-in gate no longer download,
parse or execute the fork. Time-to-canvas on first open pays the lazy
payload above (~1.29 MB gzip; at 10 Mb/s ≈ 1 s of transfer, less on
repeat visits: the chunks stay in the PWA precache, so an installed
PWA opens the canvas from cache and offline canvas keeps working).
Self-hosted `/fonts` are unchanged and still excluded from the precache.

Two traps worth remembering:

1. **Manual chunks for big lazy libs are poison here.** With
   `manualChunks` forcing an `excalidraw` chunk, shared CJS wrappers
   (React) were parked inside it, so every initial chunk imported from
   the 4 MB chunk and Vite modulepreloaded it despite the dynamic
   import. Removing only the excalidraw rule moved the same trap to
   the `mermaid` manual chunk (1.47 MB gzip preloaded). The fix is no
   manual chunks for excalidraw/monaco/mermaid/katex — natural
   splitting behind the dynamic imports — while keeping the small
   always-loaded vendor chunks (react/query/i18n/markdown). Trade-off:
   the PWA precache manifest grows from 167 to 450 entries (locales
   and language chunks split naturally) at the same total bytes
   (~15.8 MiB); trimming non-fr/en locales from the precache is a
   possible follow-up.
2. **Collab now connects when the canvas first opens**, not behind the
   dashboard. Presence/collab semantics while viewing a canvas are
   unchanged (`Collab` component untouched, embeddables untouched);
   a user who never opens a canvas in a session simply never opens
   the socket. `usePad` already applied the fetched scene whenever
   the imperative API appeared, so no data path changed.
