import { afterEach, expect, it, vi } from 'vitest';
import { saveChatPad } from './saveChatPad';

afterEach(() => { vi.restoreAllMocks(); });

it('creates a document with question, answer, linked passages and frozen provenance, then snapshots it', async () => {
  const request = vi.spyOn(globalThis, 'fetch')
    .mockResolvedValueOnce(Response.json({ id: 'new' }))
    .mockResolvedValueOnce(Response.json({ id: 'version' }));
  expect(await saveChatPad('Quel code ?', {
    role: 'assistant', content: '4213 [[1]]',
    sources: [{ n: 1, pad_id: 'p1', pad_name: 'Lab', chunk_text: 'Code 4213', score: 1 }],
    provenance: { generationId: 'generation', model: 'llama3', provider: 'Ollama',
      generatedAt: '2026-12-29T10:00:00Z', filters: { tag: 'alpha', folder: 'Cours', since: '2025-01-01' },
      personaId: 'builtin-socratic', personaName: 'Tuteur socratique' },
  })).toBe('new');
  expect(request.mock.calls[0]?.[0]).toBe('/api/pad/new');
  const body = JSON.parse(String(request.mock.calls[0]?.[1]?.body));
  expect(body.pad_type).toBe('document');
  for (const part of ['Quel code ?', '4213 [[1]]', '[Lab](/pad/p1)', 'Code 4213', 'llama3', '2026', 'alpha', 'Cours', '2025-01-01',
    'Tuteur socratique']) {
    expect(body.content).toContain(part);
  }
  expect(request.mock.calls[1]?.[0]).toBe('/api/pad/new/versions/snapshot');
});
