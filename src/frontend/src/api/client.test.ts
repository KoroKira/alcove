import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, apiFetch, apiV1, ApiError } from './client';
import i18n from '../i18n';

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

describe('apiFetch raw variant', () => {
  it('returns the raw Response for non-2xx so callers keep status semantics', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ detail: 'conflict' }, 409)));
    const res = await apiFetch('/api/pad/x/data', { method: 'PUT', body: '{}' });
    expect(res.status).toBe(409);
    expect(fetch).toHaveBeenCalledWith('/api/pad/x/data', expect.objectContaining({
      credentials: 'include',
    }));
  });

  it('passes FormData through untouched without forcing a JSON Content-Type', async () => {
    const fetchMock = vi.fn().mockResolvedValue(json({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);
    const fd = new FormData();
    fd.append('file', new Blob(['x']), 'a.pdf');
    const res = await apiFetch('/api/ingest/pdf', { method: 'POST', body: fd });
    expect(res.status).toBe(200);
    const init = fetchMock.mock.calls[0]![1] as RequestInit;
    expect(init.body).toBe(fd);
    expect(init.headers).toEqual({ 'Accept-Language': i18n.language });
    expect(init.credentials).toBe('include');
  });

  it('keeps the raw streaming body and caller AbortSignal for SSE callers', async () => {
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode('data: {"kind":"done"}\n'));
        controller.close();
      },
    });
    const fetchMock = vi.fn().mockResolvedValue(new Response(stream, { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const ctrl = new AbortController();
    const res = await apiFetch('/api/ai/pull', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: 'llama3.2' }),
      signal: ctrl.signal,
    });
    expect(fetchMock.mock.calls[0]![1].signal).toBe(ctrl.signal);
    await expect(res.text()).resolves.toContain('"kind":"done"');
  });

  it('retries transient GET 5xx only when opted in, never POST by default', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(json({}, 503))
      .mockResolvedValueOnce(json({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);
    const res = await apiFetch('/api/flaky', { retries: 2, sleep: async () => {} });
    expect(res.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(2);

    fetchMock.mockClear().mockResolvedValue(json({}, 503));
    const post = await apiFetch('/api/thing', { method: 'POST', sleep: async () => {} });
    expect(post.status).toBe(503);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe('offline write guard (issue #53)', () => {
  const setOnLine = (value: boolean) => {
    Object.defineProperty(window.navigator, 'onLine', { configurable: true, get: () => value });
  };

  it('blocks pad writes immediately while offline, without touching fetch', async () => {
    setOnLine(false);
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    try {
      await expect(api.put('/api/pad/abc/data', { body: {} }))
        .rejects.toMatchObject({ code: 'offline', kind: 'network', status: 0 });
      await expect(apiFetch('/api/pad/abc/doc', { method: 'PUT', body: '{}' }))
        .rejects.toMatchObject({ code: 'offline' });
      await expect(api.post('/api/v1/capture', { body: { text: 'x' } }))
        .rejects.toMatchObject({ code: 'offline' });
      expect(fetchMock).not.toHaveBeenCalled();
    } finally {
      setOnLine(true);
    }
  });

  it('still lets reads through offline so the service worker can answer from cache', async () => {
    setOnLine(false);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ ok: true })));
    try {
      await expect(api.get('/api/pad/abc')).resolves.toEqual({ ok: true });
    } finally {
      setOnLine(true);
    }
  });

  it('does not block non-pad writes or writes while online', async () => {
    setOnLine(false);
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => json({ ok: true })));
    try {
      await expect(api.post('/api/ai/chat', { body: {} })).resolves.toEqual({ ok: true });
    } finally {
      setOnLine(true);
    }
    await expect(api.put('/api/pad/abc/data', { body: {} })).resolves.toEqual({ ok: true });
  });
});

describe('Accept-Language propagation', () => {
  it('sends the active UI language on apiRequest and apiFetch', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => json({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);

    await api.get('/api/thing');
    expect(fetchMock.mock.calls[0]![1].headers).toMatchObject({
      Accept: 'application/json',
      'Accept-Language': i18n.language,
    });

    await apiFetch('/api/thing', { method: 'POST', body: '{}' });
    expect(fetchMock.mock.calls[1]![1].headers).toEqual({
      'Accept-Language': i18n.language,
    });
  });

  it('never overrides a caller-provided Accept-Language, any casing', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => json({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);

    await api.get('/api/thing', { headers: { 'accept-language': 'es' } });
    const headers = fetchMock.mock.calls[0]![1].headers as Record<string, string>;
    expect(headers['accept-language']).toBe('es');
    expect(headers['Accept-Language']).toBeUndefined();

    await apiFetch('/api/thing', { headers: new Headers({ 'Accept-Language': 'de' }) });
    const merged = fetchMock.mock.calls[1]![1].headers as Headers;
    expect(merged.get('accept-language')).toBe('de');
  });
});
