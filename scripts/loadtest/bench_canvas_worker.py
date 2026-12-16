#!/usr/bin/env python3
"""Benchmark: backend canvas hot paths on very large pads (issue #55).

Synthetic pads of 1k/5k/10k Excalidraw-shaped elements, measuring the work
the canvas worker does for every realtime ``scene_update`` message:

- ``reconcile_incremental``  merge a 1-element diff (one drag frame)
- ``reconcile_full_identical`` merge a full-scene resync that changes nothing
- ``reconcile_full_one_change`` full-scene resync carrying one edit
- ``cache_dumps`` / ``cache_loads``  ``Pad.cache()`` JSON write / the
  ``Pad.from_redis`` JSON read that ``get_by_id`` does per message
- ``drag_second``  60 incremental messages back to back, each paying
  reconcile + cache dumps + cache loads (what an unthrottled 60 fps drag
  used to ask of the worker, minus Redis/DB round trips)
- ``reconcile_indexed``  the same 1-element diff applied through the
  worker-held ``ElementIndex`` (O(diff), in place)
- ``drag_second_debounced``  60 indexed applies + ONE cache dumps: the
  in-memory worker state with debounced flush (structural lot, #55).
  Excludes the per-message hmget freshness check and the flush eval
  (Redis round trips, small fields) and the schema-validation walk the
  fast path skips; includes the one flush a drag second pays.

Pure stdlib: imports only ``workers/canvas_reconcile.py`` (no FastAPI /
Redis / Postgres), so it runs anywhere Python 3.11+ does:

    python3 scripts/loadtest/bench_canvas_worker.py [--check] [--json]

``--check`` fails (exit 1) when a median exceeds its budget by >20%.
Budgets are deliberately loose (shared CI runners are noisy); they exist
to catch order-of-magnitude regressions, not to grade hardware. Numbers
recorded for issue #55 live in docs/CANVAS_PERFORMANCE.md.
"""

import argparse
import copy
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src" / "backend"))

from workers.canvas_reconcile import ElementIndex, reconcile_elements  # noqa: E402

SIZES = (1_000, 5_000, 10_000)

# Budgets in ms (median) per size, ~4-10x the 2026-12-15 node-01 medians in
# docs/CANVAS_PERFORMANCE.md. --check allows a further +20%.
BUDGETS_MS = {
    # size: {metric: budget_ms}
    1_000: {"reconcile_incremental": 2.0, "cache_dumps": 8.0, "cache_loads": 8.0,
            "reconcile_indexed": 0.5, "drag_second_debounced": 12.0},
    5_000: {"reconcile_incremental": 8.0, "cache_dumps": 40.0, "cache_loads": 40.0,
            "reconcile_indexed": 0.5, "drag_second_debounced": 60.0},
    10_000: {"reconcile_incremental": 16.0, "cache_dumps": 80.0, "cache_loads": 80.0,
             "reconcile_indexed": 0.5, "drag_second_debounced": 120.0},
}


def make_element(i: int) -> dict:
    """One rectangle with the field set Excalidraw actually persists."""
    return {
        "id": f"el-{i:06d}",
        "type": "rectangle",
        "x": float((i % 100) * 140),
        "y": float((i // 100) * 90),
        "width": 120.0,
        "height": 64.0,
        "angle": 0,
        "strokeColor": "#1e1e1e",
        "backgroundColor": "transparent",
        "fillStyle": "solid",
        "strokeWidth": 2,
        "strokeStyle": "solid",
        "roughness": 1,
        "opacity": 100,
        "groupIds": [],
        "frameId": None,
        "roundness": {"type": 3},
        "seed": 1_000_000 + i,
        "version": 3,
        "versionNonce": 2_000_000 + i,
        "isDeleted": False,
        "boundElements": None,
        "updated": 1_760_000_000_000,
        "link": None,
        "locked": False,
        "index": f"a{i:06d}",
        "customData": None,
    }


def make_pad(n: int) -> dict:
    return {
        "elements": [make_element(i) for i in range(n)],
        "appState": {"scrollX": 0, "scrollY": 0, "zoom": {"value": 1}},
        "files": {},
    }


def median_ms(fn, repeats: int) -> float:
    fn()  # warmup
    samples = []
    for _ in range(repeats):
        start = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - start) * 1000)
    return statistics.median(samples)


def bench_size(n: int) -> dict:
    pad = make_pad(n)
    elements = pad["elements"]
    repeats = 30 if n <= 1_000 else 15 if n <= 5_000 else 9

    changed = copy.deepcopy(elements[n // 2])
    changed["x"] += 5.0
    changed["version"] += 1
    changed["versionNonce"] += 7

    full_identical = copy.deepcopy(elements)
    full_one_change = copy.deepcopy(elements)
    full_one_change[n // 2] = copy.deepcopy(changed)

    serialized = json.dumps(pad)

    def drag_second():
        # 60 drag frames, each: merge 1-element diff into the stored pad,
        # then the full cache rewrite + the next message's cache read.
        current = elements
        for frame in range(60):
            moved = dict(changed, x=changed["x"] + frame, version=changed["version"] + frame)
            current, _ = reconcile_elements(current, [moved])
            blob = json.dumps({"elements": current, "appState": pad["appState"], "files": {}})
            json.loads(blob)

    # Indexed in-place apply: each call must carry a fresh version or
    # the merge (correctly) reports no change and skips the replace.
    indexed_elements = copy.deepcopy(elements)
    index = ElementIndex.build(indexed_elements)
    assert index is not None
    counter = {"version": changed["version"]}

    def apply_indexed():
        counter["version"] += 1
        moved = dict(changed, x=changed["x"] + counter["version"],
                     version=counter["version"],
                     versionNonce=changed["versionNonce"] + counter["version"])
        assert index.apply([moved]) is True

    def drag_second_debounced():
        for _ in range(60):
            apply_indexed()
        json.dumps({"elements": indexed_elements,
                    "appState": pad["appState"], "files": {}})

    return {
        "elements": n,
        "payload_bytes": len(serialized),
        "diff_payload_bytes": len(json.dumps({"elements": [changed]})),
        "reconcile_incremental_ms": median_ms(
            lambda: reconcile_elements(elements, [changed]), repeats),
        "reconcile_full_identical_ms": median_ms(
            lambda: reconcile_elements(elements, full_identical), repeats),
        "reconcile_full_one_change_ms": median_ms(
            lambda: reconcile_elements(elements, full_one_change), repeats),
        "cache_dumps_ms": median_ms(lambda: json.dumps(pad), repeats),
        "cache_loads_ms": median_ms(lambda: json.loads(serialized), repeats),
        "drag_second_ms": median_ms(drag_second, 2),
        "reconcile_indexed_ms": median_ms(apply_indexed, repeats * 4),
        "drag_second_debounced_ms": median_ms(drag_second_debounced, 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="exit 1 if a median beats its budget by >20%%")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()

    results = [bench_size(n) for n in SIZES]

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print(f"{'elements':>8} {'payload':>10} {'diff':>7} "
              f"{'recon-inc':>10} {'recon-full=':>11} {'recon-full~':>11} "
              f"{'dumps':>8} {'loads':>8} {'drag60':>9} "
              f"{'recon-idx':>10} {'drag60-deb':>11}")
        for r in results:
            print(f"{r['elements']:>8} {r['payload_bytes']/1e6:>8.2f}MB "
                  f"{r['diff_payload_bytes']:>6}B "
                  f"{r['reconcile_incremental_ms']:>8.2f}ms "
                  f"{r['reconcile_full_identical_ms']:>9.2f}ms "
                  f"{r['reconcile_full_one_change_ms']:>9.2f}ms "
                  f"{r['cache_dumps_ms']:>6.2f}ms {r['cache_loads_ms']:>6.2f}ms "
                  f"{r['drag_second_ms']:>7.0f}ms "
                  f"{r['reconcile_indexed_ms']:>8.3f}ms "
                  f"{r['drag_second_debounced_ms']:>9.0f}ms")

    if args.check:
        failures = []
        for r in results:
            for metric, budget in BUDGETS_MS[r["elements"]].items():
                value = r[f"{metric}_ms"]
                if value > budget * 1.2:
                    failures.append(
                        f"{r['elements']} elements {metric}: {value:.2f}ms "
                        f"> budget {budget:.2f}ms (+20%)")
        if failures:
            print("BUDGET REGRESSION:", *failures, sep="\n  ", file=sys.stderr)
            return 1
        print("budgets OK (within +20%)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
