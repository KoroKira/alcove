// Benchmark: vault-import client-side transform speed (issue #70).
//
// Measures the exact production transform code
// (src/frontend/src/lib/obsidianImport.ts) on a deterministic synthetic
// vault: Markdown notes with YAML frontmatter, [[wikilinks]] and Notion
// relative links, plus Notion-style CSV databases. This is the parse /
// transform half of an import only. It deliberately excludes file reading,
// the HTTP upload, pad creation in PostgreSQL and RAG indexing, which
// depend on the server and the network; docs/BENCHMARK.md states that
// boundary instead of hiding it inside a single "import speed" number.
//
// Requires Node >= 22.6 (type stripping for the .ts import; Node 24
// does it by default). No npm dependencies: obsidianImport.ts only
// lazy-loads jszip for zip expansion, which this bench does not call.
//
//   node scripts/benchmark/bench_import.mjs [--quick]

import { performance } from 'node:perf_hooks';
import {
  transformImportedMarkdown,
  csvToDatabaseData,
  planVaultImport,
} from '../../src/frontend/src/lib/obsidianImport.ts';

const quick = process.argv.includes('--quick');

// Deterministic LCG so every run generates the same vault.
let seed = 0x2f6e2b1;
function rand() {
  seed = (seed * 1664525 + 1013904223) >>> 0;
  return seed / 0x100000000;
}

const WORDS = (
  'atelier capteur thermique impression orbite capteur mesure prototype ' +
  'caloduc capillaire soudure aluminium titane essai vibration fatigue ' +
  'revue conception interface télémesure batterie panneau solaire'
).split(' ');

function sentence(n) {
  const words = [];
  for (let i = 0; i < n; i += 1) words.push(WORDS[Math.floor(rand() * WORDS.length)]);
  return words.join(' ');
}

function makeNote(i) {
  const lines = [
    '---',
    `title: Note ${i}`,
    'tags: [atelier, essai]',
    `aliases: [N${i}]`,
    'status: draft',
    '---',
    '',
    `# Note ${i}`,
    '',
  ];
  for (let p = 0; p < 8; p += 1) {
    lines.push(
      `${sentence(18)}. Voir [[Note ${(i + 1) % 500}]] et ` +
      `[Dossier](Dossier/Note%20${(i + 2) % 500}%20${'a'.repeat(32)}.md).`,
      '',
    );
  }
  return lines.join('\n');
}

function makeCsv(rows) {
  const lines = ['Name,Status,Owner,Due,Priority,Score,Notes,Tags'];
  for (let i = 0; i < rows; i += 1) {
    lines.push(
      `"Item ${i}",In progress,Owner ${i % 12},2026-12-01,High,${i % 100},` +
      `"${sentence(6)}","tag${i % 7}"`,
    );
  }
  return lines.join('\n');
}

function bench(fn, repeats) {
  // One warmup, then timed repeats; report the median wall time.
  fn();
  const times = [];
  for (let r = 0; r < repeats; r += 1) {
    const t0 = performance.now();
    fn();
    times.push(performance.now() - t0);
  }
  times.sort((a, b) => a - b);
  return times[Math.floor(times.length / 2)];
}

const noteSizes = quick ? [100] : [100, 1000, 5000];
const csvSizes = quick ? [1000] : [1000, 10000];
const results = { markdown_vault: [], notion_csv: [], plan: null };

for (const n of noteSizes) {
  seed = 0x2f6e2b1;
  const notes = Array.from({ length: n }, (_, i) => makeNote(i));
  const bytes = notes.reduce((sum, s) => sum + Buffer.byteLength(s), 0);
  const ms = bench(() => {
    for (const note of notes) transformImportedMarkdown(note);
  }, n >= 5000 ? 3 : 5);
  results.markdown_vault.push({
    notes: n,
    input_bytes: bytes,
    median_ms: ms,
    notes_per_second: n / (ms / 1000),
    mib_per_second: bytes / 1048576 / (ms / 1000),
  });
}

for (const rows of csvSizes) {
  seed = 0x2f6e2b1;
  const csv = makeCsv(rows);
  const ms = bench(() => csvToDatabaseData(csv), 5);
  results.notion_csv.push({
    rows,
    input_bytes: Buffer.byteLength(csv),
    median_ms: ms,
    rows_per_second: rows / (ms / 1000),
  });
}

// Import planning (file selection / dedup / ordering) on File objects,
// the step that runs before any upload starts.
{
  const files = Array.from({ length: quick ? 200 : 2000 }, (_, i) => {
    const f = new File(['# x'], `Note ${i}.md`, { type: 'text/markdown' });
    Object.defineProperty(f, 'webkitRelativePath', {
      value: `Vault/Dossier ${i % 20}/Note ${i}.md`,
    });
    return f;
  });
  const ms = bench(() => planVaultImport(files), 5);
  results.plan = { files: files.length, median_ms: ms };
}

console.log(JSON.stringify(results, null, 2));
