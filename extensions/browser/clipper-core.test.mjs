// Unit tests for the web clipper pure logic. Run: node --test
// extensions/browser/clipper-core.test.mjs  (no dependencies)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const core = require('./clipper-core.js');

test('normalizeInstance adds https and strips path/port kept in origin', () => {
  assert.equal(core.normalizeInstance('app-alcove.codicam.fr'), 'https://app-alcove.codicam.fr');
  assert.equal(core.normalizeInstance('http://127.0.0.1:18011/'), 'http://127.0.0.1:18011');
  assert.equal(core.normalizeInstance(''), '');
  assert.equal(core.normalizeInstance('http://['), '');
});

test('permissionPattern drops the port (Chrome match patterns, #152)', () => {
  assert.equal(core.permissionPattern('http://127.0.0.1:18011'), 'http://127.0.0.1/*');
  assert.equal(core.permissionPattern('https://app-alcove.codicam.fr'), 'https://app-alcove.codicam.fr/*');
});

test('formatBlocks cleans headings, lists, quotes and duplicates', () => {
  const out = core.formatBlocks([
    { tag: 'h1', text: '  Titre   principal ' },
    { tag: 'p', text: 'Premier paragraphe.' },
    { tag: 'p', text: 'Premier paragraphe.' },
    { tag: 'h2', text: 'Section' },
    { tag: 'li', text: 'point un' },
    { tag: 'li', text: 'point deux' },
    { tag: 'blockquote', text: 'citation\nsur deux lignes' },
    { tag: 'p', text: '   ' },
  ]);
  assert.equal(
    out,
    '# Titre principal\n\nPremier paragraphe.\n\n## Section\n\n- point un\n\n- point deux\n\n> citation\n> sur deux lignes',
  );
});

test('formatBlocks caps the output size', () => {
  const out = core.formatBlocks([{ tag: 'p', text: 'x'.repeat(500) }], 100);
  assert.equal(out.length, 100);
});

test('buildPayload selection keeps text, page falls back to URL-only when short', () => {
  const sel = core.buildPayload({
    mode: 'selection', url: 'https://e.example/a', title: 'A', text: ' choisi ',
  });
  assert.deepEqual(sel, {
    kind: 'selection', url: 'https://e.example/a', title: 'A', text: 'choisi',
  });
  const shortPage = core.buildPayload({
    mode: 'page', url: 'https://e.example/a', title: 'A', text: 'trop court',
  });
  assert.equal(shortPage.text, undefined); // server extracts instead
  const longPage = core.buildPayload({
    mode: 'page', url: 'https://e.example/a', title: 'A', text: 'mot '.repeat(100),
  });
  assert.ok(longPage.text.length >= 200);
});

test('buildPayload screenshot carries image and destination', () => {
  const payload = core.buildPayload({
    mode: 'screenshot',
    url: 'https://e.example/a',
    title: 'A',
    screenshot: 'data:image/jpeg;base64,/9j/xx',
    destinationId: 'pad-123',
  });
  assert.equal(payload.kind, 'screenshot');
  assert.equal(payload.screenshot, 'data:image/jpeg;base64,/9j/xx');
  assert.equal(payload.destination_pad_id, 'pad-123');
  assert.equal(core.payloadIsEmpty(payload), false);
  assert.equal(core.payloadIsEmpty({ kind: 'page' }), true);
});

test('idempotencyInput differs by destination and content', () => {
  const base = { kind: 'page', url: 'https://e.example/a', text: 'hello' };
  assert.notEqual(
    core.idempotencyInput(base),
    core.idempotencyInput({ ...base, destination_pad_id: 'pad-1' }),
  );
  assert.notEqual(
    core.idempotencyInput(base),
    core.idempotencyInput({ ...base, text: 'other' }),
  );
  assert.equal(core.idempotencyInput(base), core.idempotencyInput({ ...base }));
});

test('screenshot shrink threshold and destination label', () => {
  assert.equal(core.screenshotNeedsShrink('data:image/jpeg;base64,abc'), false);
  assert.equal(core.screenshotNeedsShrink('x'.repeat(core.MAX_SCREENSHOT_CHARS + 1)), true);
  assert.equal(core.destinationLabel({ display_name: 'Veille', folder: 'Recherche' }), 'Recherche / Veille');
  assert.equal(core.destinationLabel({ display_name: 'Veille' }), 'Veille');
});
