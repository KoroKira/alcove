// Benchmark: frontend canvas hot paths on very large pads (issue #55).
//
// Synthetic pads of 1k/5k/10k Excalidraw-shaped elements. The measured
// operations are the Alcove-side scans that run around the Excalidraw fork
// (the fork itself is not patchable in-repo, issue #28), replicated here
// statement-for-statement from the sources named below so the numbers track
// the real code; keep them in sync when those functions change:
//
// - sceneVersionScan   Collab.handleSceneChange -> getSceneVersion(elements)
//                      (sum of element versions), paid on EVERY onChange,
//                      including pure pan/zoom/selection frames.
// - diffFilterScan     Portal.broadcastSceneUpdate(syncAll=false) filter
//                      against broadcastedElementVersions, per broadcast.
// - stringifyDiff      JSON.stringify of a 1-element scene_update payload.
// - stringifyFull      JSON.stringify of a full-scene payload (SCENE_INIT /
//                      reconnect resync / periodic full sync).
// - parseFull          JSON.parse of that payload on the receiving peer.
// - restoreMap         Collab.restoreRemoteElements' id->wire Map + remap.
// - rulerSelectionScan RulerPanel.refresh selection filter (Set lookup),
//                      paid on every onChange while anything is selected.
// - emptyCheckScan     App.tsx onChange emptiness check (`some`, exits at
//                      the first live element), per onChange.
//
// Headless render/pan/zoom FPS inside the fork is NOT measurable here (no
// browser); docs/CANVAS_PERFORMANCE.md states that limit explicitly.
//
//   node scripts/loadtest/bench_canvas.mjs [--check] [--json]
//
// --check fails when a median exceeds its budget by >20%. Budgets are
// loose on purpose (noisy shared runners): they catch order-of-magnitude
// regressions. Recorded numbers: docs/CANVAS_PERFORMANCE.md.

const SIZES = [1_000, 5_000, 10_000];

// Budgets in ms (median), ~4-8x the 2026-12-15 node-01 medians so a
// slow shared runner does not flake; they catch order-of-magnitude
// regressions, and --check allows a further +20%.
const BUDGETS_MS = {
  1000: { sceneVersionScan: 0.1, stringifyFull: 8, parseFull: 8 },
  5000: { sceneVersionScan: 0.25, stringifyFull: 40, parseFull: 40 },
  10000: { sceneVersionScan: 0.5, stringifyFull: 80, parseFull: 80 },
};

function makeElement(i) {
  return {
    id: `el-${String(i).padStart(6, "0")}`,
    type: "rectangle",
    x: (i % 100) * 140,
    y: Math.floor(i / 100) * 90,
    width: 120,
    height: 64,
    angle: 0,
    strokeColor: "#1e1e1e",
    backgroundColor: "transparent",
    fillStyle: "solid",
    strokeWidth: 2,
    strokeStyle: "solid",
    roughness: 1,
    opacity: 100,
    groupIds: [],
    frameId: null,
    roundness: { type: 3 },
    seed: 1_000_000 + i,
    version: 3,
    versionNonce: 2_000_000 + i,
    isDeleted: false,
    boundElements: null,
    updated: 1_760_000_000_000,
    link: null,
    locked: false,
    index: `a${String(i).padStart(6, "0")}`,
    customData: null,
  };
}

function medianMs(fn, repeats) {
  fn(); // warmup
  const samples = [];
  for (let r = 0; r < repeats; r++) {
    const start = performance.now();
    fn();
    samples.push(performance.now() - start);
  }
  samples.sort((a, b) => a - b);
  return samples[Math.floor(samples.length / 2)];
}

function benchSize(n) {
  const elements = Array.from({ length: n }, (_, i) => makeElement(i));
  const repeats = n <= 1_000 ? 50 : n <= 5_000 ? 25 : 15;

  const broadcasted = new Map(elements.map((e) => [e.id, e.version]));
  const changed = { ...elements[n >> 1], x: elements[n >> 1].x + 5, version: 4 };
  const withChange = elements.slice();
  withChange[n >> 1] = changed;

  const fullPayload = JSON.stringify({
    type: "scene_update",
    data: { update_subtype: "SCENE_UPDATE", elements },
  });
  const diffPayload = JSON.stringify({
    type: "scene_update",
    data: { update_subtype: "SCENE_UPDATE", elements: [changed] },
  });
  const selectedIds = elements.slice(0, 50).map((e) => e.id);

  return {
    elements: n,
    fullPayloadBytes: fullPayload.length,
    diffPayloadBytes: diffPayload.length,
    // getSceneVersion: reduce over versions (fork implementation).
    sceneVersionScanMs: medianMs(
      () => elements.reduce((acc, e) => acc + e.version, 0), repeats),
    // Portal.broadcastSceneUpdate diff filter.
    diffFilterScanMs: medianMs(
      () => withChange.filter(
        (e) => e.version > (broadcasted.get(e.id) || -1)), repeats),
    stringifyDiffMs: medianMs(
      () => JSON.stringify({ elements: [changed] }), repeats),
    stringifyFullMs: medianMs(
      () => JSON.stringify({ elements }), repeats),
    parseFullMs: medianMs(() => JSON.parse(fullPayload), repeats),
    // Collab.restoreRemoteElements map + remap (restoreElements itself is
    // fork code and excluded; this is the Alcove wrapper around it).
    restoreMapMs: medianMs(() => {
      const wireById = new Map(elements.map((e) => [e.id, e]));
      return elements.map((e) => {
        const wire = wireById.get(e.id);
        return wire ? { ...e, version: wire.version, versionNonce: wire.versionNonce } : e;
      });
    }, repeats),
    // RulerPanel.refresh selection filter (Set lookup since #55; the old
    // Array.includes version measured 0.49 ms @5k / 1.04 ms @10k).
    rulerSelectionScanMs: medianMs(() => {
      const idSet = new Set(selectedIds);
      return elements.filter((e) => idSet.has(e.id) && !e.isDeleted);
    }, repeats),
    // App.tsx emptiness check since #55 (`some` early-exit; the old
    // getSceneElements() filter measured 0.06-0.07 ms @5k-10k and also
    // setState on every frame).
    emptyCheckScanMs: medianMs(
      () => !elements.some((e) => !e.isDeleted), repeats),
  };
}

const results = SIZES.map(benchSize);

if (process.argv.includes("--json")) {
  console.log(JSON.stringify(results, null, 2));
} else {
  const f = (v) => v.toFixed(3).padStart(8);
  console.log(
    "elements  payload   diff   version  diffFilt  strDiff  strFull  parseFull  restoreMap  rulerSel  emptyChk  (ms, median)");
  for (const r of results) {
    console.log(
      `${String(r.elements).padStart(8)} ${(r.fullPayloadBytes / 1e6).toFixed(2)}MB ` +
      `${String(r.diffPayloadBytes).padStart(5)}B ${f(r.sceneVersionScanMs)} ` +
      `${f(r.diffFilterScanMs)} ${f(r.stringifyDiffMs)} ${f(r.stringifyFullMs)} ` +
      `${f(r.parseFullMs)} ${f(r.restoreMapMs)} ${f(r.rulerSelectionScanMs)} ` +
      `${f(r.emptyCheckScanMs)}`);
  }
}

if (process.argv.includes("--check")) {
  const failures = [];
  for (const r of results) {
    for (const [metric, budget] of Object.entries(BUDGETS_MS[r.elements])) {
      const value = r[`${metric}Ms`];
      if (value > budget * 1.2) {
        failures.push(`${r.elements} elements ${metric}: ${value.toFixed(3)}ms > budget ${budget}ms (+20%)`);
      }
    }
  }
  if (failures.length) {
    console.error("BUDGET REGRESSION:\n  " + failures.join("\n  "));
    process.exit(1);
  }
  console.log("budgets OK (within +20%)");
}
