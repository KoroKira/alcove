import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, apiV1, ApiError } from './client';

const json = (body: unknown, status = 200) => new Response(
  JSON.stringify(body),
  { status, headers: { 'Content-Type': 'application/json' } },
);

afterEach(() => vi.unstubAllGlobals());

describe('versioned API client', () => {
  it('uses the v1 route and normalizes structured API errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      json({ detail: { code: 'forbidden', message: 'Not allowed' } }, 403),
    ));

    await expect(apiV1.getPad('pad/one')).rejects.toMatchObject({
      status: 403,
      code: 'forbidden',
      message: 'Not allowed',
      kind: 'http',
    });
    expect(fetch).toHaveBeenCalledWith('/api/v1/pads/pad%2Fone', expect.objectContaining({
      credentials: 'include',
      headers: expect.objectContaining({ Accept: 'application/json' }),
    }));
  });
});

describe('unified api client', () => {
  it('serializes JSON bodies and returns 204 as undefined', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(api.post('/api/thing', { body: { a: 1 } })).resolves.toBeUndefined();
    expect(fetchMock).toHaveBeenCalledWith('/api/thing', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ a: 1 }),
      headers: expect.objectContaining({ 'Content-Type': 'application/json' }),
    }));
  });

  it('retries transient GET failures with bounded attempts', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(json({ detail: 'boom' }, 503))
      .mockResolvedValueOnce(json({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(api.get('/api/flaky', { sleep: async () => {} })).resolves.toEqual({ ok: true });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('does not retry non-idempotent POST or client errors', async () => {
    const fetchMock = vi.fn().mockResolvedValue(json({ detail: 'nope' }, 500));
    vi.stubGlobal('fetch', fetchMock);
    await expect(api.post('/api/thing', { body: {}, sleep: async () => {} }))
      .rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    fetchMock.mockClear();
    fetchMock.mockResolvedValue(json({ detail: 'bad' }, 400));
    await expect(api.get('/api/thing', { sleep: async () => {} })).rejects.toMatchObject({ status: 400 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('wraps network failures as retryable ApiError', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')));
    await expect(api.get('/api/thing', { retries: 0 })).rejects.toMatchObject({
      kind: 'network',
      status: 0,
      retryable: true,
    });
  });

  it('passes caller aborts through untouched', async () => {
    const controller = new AbortController();
    vi.stubGlobal('fetch', vi.fn().mockImplementation((_url: string, init: RequestInit) =>
      new Promise((_resolve, reject) => {
        init.signal?.addEventListener('abort', () =>
          reject(new DOMException('aborted', 'AbortError')));
      })));
    const promise = api.get('/api/thing', { signal: controller.signal });
    controller.abort();
    await expect(promise).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('turns its own timeout into a typed ApiError', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation((_url: string, init: RequestInit) =>
      new Promise((_resolve, reject) => {
        init.signal?.addEventListener('abort', () =>
          reject(new DOMException('aborted', 'AbortError')));
      })));
    await expect(api.get('/api/slow', { timeoutMs: 5, retries: 0 }))
      .rejects.toMatchObject({ kind: 'timeout', code: 'timeout' });
  });
});
