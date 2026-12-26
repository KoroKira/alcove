import { expect, it, vi } from 'vitest';
import type { apiFetch } from '../api/client';
import { appendToDocumentPad } from './appendToDocumentPad';

it('GET 500 stops the import before PUT', async () => {
  const request = vi.fn<typeof apiFetch>().mockResolvedValueOnce(Response.json({}, { status: 500 }));
  const result = await appendToDocumentPad('pad', 'new', request).catch(error => error);
  expect(request.mock.calls).toEqual([['/api/pad/pad']]);
  expect(result).toBeInstanceOf(Error);
});

it.each([
  ['network error', () => Promise.reject(new Error('offline'))],
  ['invalid JSON', () => Promise.resolve(new Response('{'))],
  ['missing content', () => Promise.resolve(Response.json({}))],
  ['non-string content', () => Promise.resolve(Response.json({ content: 42 }))],
] as const)('never writes after %s', async (_, read) => {
  const request = vi.fn<typeof apiFetch>().mockImplementationOnce(read);
  await expect(appendToDocumentPad('pad', 'new', request)).rejects.toThrow();
  expect(request).toHaveBeenCalledTimes(1);
});

it.each([
  [{ content: 'old', updated_at: 'v1' }, { content: 'old\n\nnew', expected_updated_at: 'v1' }],
  [{ data: { content: 'legacy', updated_at: 'v2' } }, { content: 'legacy\n\nnew', expected_updated_at: 'v2' }],
  [{ content: '', updated_at: '' }, { content: 'new' }],
])('appends to %j', async (pad, expected) => {
  const request = vi.fn<typeof apiFetch>()
    .mockResolvedValueOnce(Response.json(pad))
    .mockResolvedValueOnce(new Response());
  await appendToDocumentPad('pad', 'new', request);
  expect(request).toHaveBeenNthCalledWith(2, '/api/pad/pad/doc', expect.objectContaining({ method: 'PUT' }));
  expect(JSON.parse(String(request.mock.calls[1]![1]?.body))).toEqual({ ...expected, format: 'markdown' });
});

it('reads fresh content and version after a conflict', async () => {
  const request = vi.fn<typeof apiFetch>()
    .mockResolvedValueOnce(Response.json({ content: 'old', updated_at: 'v1' }))
    .mockResolvedValueOnce(new Response(null, { status: 409 }))
    .mockResolvedValueOnce(Response.json({ content: 'fresh', updated_at: 'v2' }))
    .mockResolvedValueOnce(new Response());
  await appendToDocumentPad('pad', 'new', request);
  expect(request).toHaveBeenNthCalledWith(3, '/api/pad/pad');
  expect(JSON.parse(String(request.mock.calls[3]![1]?.body))).toEqual({
    content: 'fresh\n\nnew', format: 'markdown', expected_updated_at: 'v2',
  });
});

it.each([[500, 1], [409, 3]] as const)('rejects PUT %i after %i attempts', async (status, attempts) => {
  const request = vi.fn<typeof apiFetch>().mockImplementation(async (_, options) =>
    options?.method === 'PUT' ? new Response(null, { status }) : Response.json({ content: 'old' }),
  );
  await expect(appendToDocumentPad('pad', 'new', request)).rejects.toThrow(String(status));
  expect(request).toHaveBeenCalledTimes(attempts * 2);
});
