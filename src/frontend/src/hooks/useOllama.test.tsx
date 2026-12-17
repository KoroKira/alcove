import { renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useOllamaModels } from './useOllama';

// /api/ai/chat/preamble and the same-origin Ollama proxy both require auth.
// Polling them before sign-in (first-launch onboarding mounts behind the auth
// modal) only produced 401 console errors, so the hook accepts an `enabled`
// gate and App only mounts the AI surfaces once authenticated.
describe('useOllamaModels enabled gate', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('fires no request while disabled', async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({}) }));
    vi.stubGlobal('fetch', fetchMock);

    const { result } = renderHook(() => useOllamaModels(false));
    result.current.refresh();
    await new Promise(resolve => setTimeout(resolve, 50));

    expect(fetchMock).not.toHaveBeenCalled();
    expect(result.current.available).toBeNull();
  });

  it('polls preamble and tags once enabled', async () => {
    const fetchMock = vi.fn(async (url: string) => ({
      ok: true,
      status: 200,
      json: async () => (String(url).includes('/api/tags')
        ? { models: [{ name: 'llama3.2', size: 0, modified_at: '' }] }
        : { system: '', default_model: 'llama3.2' }),
    }));
    vi.stubGlobal('fetch', fetchMock);

    const { result, rerender } = renderHook(
      ({ enabled }: { enabled: boolean }) => useOllamaModels(enabled),
      { initialProps: { enabled: false } },
    );
    expect(fetchMock).not.toHaveBeenCalled();

    rerender({ enabled: true });
    await waitFor(() => expect(result.current.available).toBe(true));
    const urls = fetchMock.mock.calls.map(([url]) => String(url));
    expect(urls).toContain('/api/ai/chat/preamble');
    expect(urls).toContain('/api/ai/ollama/api/tags');
    expect(result.current.chatModelNames).toEqual(['llama3.2']);
  });
});
