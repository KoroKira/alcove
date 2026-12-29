import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

// vitest.config.mts runs with `isolate: false`: re-import after
// vi.resetModules() so this file's mocks always apply (see rag.test.ts).
type CitedSummaryModule = typeof import('./citedSummary');
type OllamaModule = typeof import('../hooks/useOllama');
let parseCitedSummaryDraft: CitedSummaryModule['parseCitedSummaryDraft'];
let generateCitedSummaryDraft: CitedSummaryModule['generateCitedSummaryDraft'];
let fetchCitedSummarySource: CitedSummaryModule['fetchCitedSummarySource'];
let getCitedSummary: CitedSummaryModule['getCitedSummary'];
let postCitedSummaryDraft: CitedSummaryModule['postCitedSummaryDraft'];
let oneShotLocalOllama: OllamaModule['oneShotLocalOllama'];

beforeAll(async () => {
  vi.resetModules();
  ({
    parseCitedSummaryDraft, generateCitedSummaryDraft, fetchCitedSummarySource,
    getCitedSummary, postCitedSummaryDraft,
  } = await import('./citedSummary'));
  ({ oneShotLocalOllama } = await import('../hooks/useOllama'));
});

vi.mock('../hooks/useOllama', () => ({
  oneShotLocalOllama: vi.fn().mockResolvedValue('{"bullets":[]}'),
}));

vi.mock('../api/client', () => ({
  apiFetch: vi.fn(async () => ({ ok: true, json: async () => ({}) })),
}));

function restoreMocks() {
  vi.restoreAllMocks();
  vi.mocked(oneShotLocalOllama).mockReset().mockResolvedValue('{"bullets":[]}');
}

const SOURCE = 'Alcove capture les pages web en un clic depuis le navigateur. '
  + 'Chaque résumé cite un passage exact de la source.';

describe('parseCitedSummaryDraft', () => {
  afterEach(restoreMocks);

  it('keeps a bullet whose quote is present verbatim in the source sent to the model', () => {
    const raw = JSON.stringify({
      bullets: [{ text: 'Capture en un clic', quotes: ['Alcove capture les pages web en un clic'] }],
    });
    const bullets = parseCitedSummaryDraft(raw, SOURCE);
    expect(bullets).toEqual([
      { text: 'Capture en un clic', quotes: ['Alcove capture les pages web en un clic'] },
    ]);
  });

  it('drops a quote the model invented (not present in the source sent to it)', () => {
    const raw = JSON.stringify({
      bullets: [{ text: 'Fait du café', quotes: ['Alcove prepare aussi le café chaque matin'] }],
    });
    expect(parseCitedSummaryDraft(raw, SOURCE)).toEqual([]);
  });

  it('drops the whole bullet when every quote is invented, even with a real one elsewhere', () => {
    const raw = JSON.stringify({
      bullets: [
        { text: 'Vrai', quotes: ['passage exact de la source'] },
        { text: 'Invente', quotes: ['ceci ne figure nulle part dans le texte source']  },
      ],
    });
    const bullets = parseCitedSummaryDraft(raw, SOURCE);
    expect(bullets).toHaveLength(1);
    expect(bullets[0]?.text).toBe('Vrai');
  });

  it('tolerates <think> preambles and surrounding prose around the JSON', () => {
    const raw = `<think>reasoning...</think>Voici le résumé :\n`
      + JSON.stringify({ bullets: [{ text: 'x', quotes: ['passage exact de la source'] }] })
      + '\nFin.';
    expect(parseCitedSummaryDraft(raw, SOURCE)).toEqual([
      { text: 'x', quotes: ['passage exact de la source'] },
    ]);
  });

  it('returns no bullets for malformed or empty model output', () => {
    expect(parseCitedSummaryDraft('not json at all', SOURCE)).toEqual([]);
    expect(parseCitedSummaryDraft('{}', SOURCE)).toEqual([]);
    expect(parseCitedSummaryDraft('{"bullets": "nope"}', SOURCE)).toEqual([]);
  });

  it('caps bullets and quotes per bullet', () => {
    const manyBullets = Array.from({ length: 15 }, (_, i) => ({
      text: `point ${i}`, quotes: ['passage exact de la source'],
    }));
    const bullets = parseCitedSummaryDraft(JSON.stringify({ bullets: manyBullets }), SOURCE);
    expect(bullets.length).toBeLessThanOrEqual(10);

    const manyQuotes = [{
      text: 'x',
      quotes: ['passage exact de la source', 'Alcove capture les pages web', 'en un clic depuis le navigateur', 'cite un passage exact'],
    }];
    const [bullet] = parseCitedSummaryDraft(JSON.stringify({ bullets: manyQuotes }), SOURCE);
    expect(bullet?.quotes.length).toBeLessThanOrEqual(3);
  });

  it('rejects quotes outside the length bounds', () => {
    const raw = JSON.stringify({ bullets: [{ text: 'x', quotes: ['court'] }] });
    expect(parseCitedSummaryDraft(raw, SOURCE)).toEqual([]);
  });
});

describe('generateCitedSummaryDraft', () => {
  afterEach(restoreMocks);

  it('builds a draft from a deterministic fake Ollama reply', async () => {
    vi.mocked(oneShotLocalOllama).mockResolvedValue(JSON.stringify({
      bullets: [{ text: 'Capture en un clic', quotes: ['Alcove capture les pages web en un clic'] }],
    }));
    const draft = await generateCitedSummaryDraft('llama3.2', SOURCE, 'fr');
    expect(draft.model).toBe('llama3.2');
    expect(draft.bullets).toEqual([
      { text: 'Capture en un clic', quotes: ['Alcove capture les pages web en un clic'] },
    ]);
  });

  it('propagates the explicit failure when Ollama is unreachable', async () => {
    vi.mocked(oneShotLocalOllama).mockRejectedValue(new Error('Ollama one-shot failed (503)'));
    await expect(generateCitedSummaryDraft('llama3.2', SOURCE, 'fr'))
      .rejects.toThrow('Ollama one-shot failed (503)');
  });
});

describe('HTTP helpers (#489 draft submission and history)', () => {
  afterEach(restoreMocks);

  it('fetchCitedSummarySource reads the bounded source text', async () => {
    const { apiFetch } = await import('../api/client');
    vi.mocked(apiFetch).mockResolvedValue({ ok: true, json: async () => ({ content: SOURCE }) } as Response);
    await expect(fetchCitedSummarySource('pad-1')).resolves.toBe(SOURCE);
    expect(apiFetch).toHaveBeenCalledWith('/api/ai/cited-summary/pad-1/source', { credentials: 'include' });
  });

  it('getCitedSummary surfaces an explicit error on a non-2xx response', async () => {
    const { apiFetch } = await import('../api/client');
    vi.mocked(apiFetch).mockResolvedValue({ ok: false, status: 403, json: async () => ({}) } as Response);
    await expect(getCitedSummary('pad-1')).rejects.toThrow('403');
  });

  it('postCitedSummaryDraft surfaces the backend detail on failure (stranger/insufficient cases)', async () => {
    const { apiFetch } = await import('../api/client');
    vi.mocked(apiFetch).mockResolvedValue({
      ok: false, status: 400, json: async () => ({ detail: 'Cited summary is only available for document pads' }),
    } as Response);
    await expect(postCitedSummaryDraft('pad-1', { model: 'llama3.2', bullets: [] }))
      .rejects.toThrow('Cited summary is only available for document pads');
  });
});
