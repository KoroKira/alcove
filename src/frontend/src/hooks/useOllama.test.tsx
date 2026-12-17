import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useOllamaModels } from './useOllama';

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    {children}
  </QueryClientProvider>
);

const appConfig = (ollamaEnabled: boolean) => ({
  ok: true,
  status: 200,
  json: async () => ({
    coderUrl: '', ttydUrl: '', posthogKey: '', posthogHost: '',
    devMode: false, demoMode: !ollamaEnabled, ollamaEnabled,
    registrationContactEmail: '',
  }),
});

// /api/ai/chat/preamble and the same-origin Ollama proxy both require auth.
// Polling them before sign-in (first-launch onboarding mounts behind the auth
// modal) only produced 401 console errors, so the hook accepts an `enabled`
// gate and App only mounts the AI surfaces once authenticated.
describe('useOllamaModels enabled gate', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('fires no request while disabled', async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({}) }));
    vi.stubGlobal('fetch', fetchMock);

    const { result } = renderHook(() => useOllamaModels(false), { wrapper });
    result.current.refresh();
    await new Promise(resolve => setTimeout(resolve, 50));

    expect(fetchMock).not.toHaveBeenCalled();
    expect(result.current.available).toBeNull();
  });

  it('polls preamble and tags once enabled', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (String(url).includes('/api/app/config')) return appConfig(true);
      return {
        ok: true,
        status: 200,
        json: async () => (String(url).includes('/api/tags')
          ? { models: [{ name: 'llama3.2', size: 0, modified_at: '' }] }
          : { system: '', default_model: 'llama3.2' }),
      };
    });
    vi.stubGlobal('fetch', fetchMock);

    const { result, rerender } = renderHook(
      ({ enabled }: { enabled: boolean }) => useOllamaModels(enabled),
      { initialProps: { enabled: false }, wrapper },
    );
    expect(fetchMock).not.toHaveBeenCalled();

    rerender({ enabled: true });
    await waitFor(() => expect(result.current.available).toBe(true));
    const urls = fetchMock.mock.calls.map(([url]) => String(url));
    expect(urls).toContain('/api/ai/chat/preamble');
    expect(urls).toContain('/api/ai/ollama/api/tags');
    expect(result.current.chatModelNames).toEqual(['llama3.2']);
  });

  // Public demo: no Ollama by design (ollamaEnabled: false). Polling the
  // proxy only produced a 503 every 30 s per visitor and tripped the 5xx
  // monitoring, so the hook must fire nothing and report offline at once.
  it('fires no AI request and reports offline when the server disables Ollama', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (String(url).includes('/api/app/config')) return appConfig(false);
      return { ok: false, status: 503, json: async () => ({}) };
    });
    vi.stubGlobal('fetch', fetchMock);

    const { result } = renderHook(() => useOllamaModels(true), { wrapper });
    await waitFor(() => expect(result.current.available).toBe(false));
    result.current.refresh();
    await new Promise(resolve => setTimeout(resolve, 50));

    const urls = fetchMock.mock.calls.map(([url]) => String(url));
    expect(urls).not.toContain('/api/ai/chat/preamble');
    expect(urls).not.toContain('/api/ai/ollama/api/tags');
    expect(result.current.chatModelNames).toEqual([]);
  });
});
