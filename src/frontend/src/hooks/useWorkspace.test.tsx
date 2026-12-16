import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useWorkspace, WorkspaceIntegrationDisabledError } from './useWorkspace';

describe('useWorkspace optional Coder response', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('stops polling once the optional integration is disabled', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 503,
      json: async () => ({
        detail: {
          code: 'workspace_integration_disabled',
          message: 'Workspace management is not configured on this Alcove instance.',
        },
      }),
    });
    vi.stubGlobal('fetch', fetchMock);
    const queryClient = new QueryClient({
      defaultOptions: { queries: { gcTime: Infinity } },
    });
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result, unmount } = renderHook(() => useWorkspace(), { wrapper });
    await waitFor(() => {
      expect(result.current.stateError).toBeInstanceOf(WorkspaceIntegrationDisabledError);
    });
    await new Promise(resolve => setTimeout(resolve, 5_500));

    // Count workspace-state requests only: with isolate: false, a debounced
    // save leaked by another suite sharing this worker can land inside the
    // 5.5 s window above and must not fail this assertion.
    const workspaceCalls = fetchMock.mock.calls.filter(
      ([url]) => url === '/api/workspace/state',
    );
    expect(workspaceCalls).toHaveLength(1);
    unmount();
    queryClient.clear();
  }, 8_000);

  it.each([
    ['FastAPI object detail', { code: 'workspace_integration_disabled', message: 'Workspace management is not configured on this Alcove instance.' }],
    ['string detail', 'Workspace management is not configured on this Alcove instance.'],
    ['code with reworded message', { code: 'workspace_integration_disabled', message: 'Gestion des espaces indisponible.' }],
  ])('recognizes a disabled workspace from %s', async (_label, detail) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false,
      status: 503,
      json: async () => ({ detail }),
    }));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result } = renderHook(() => useWorkspace(), { wrapper });
    await waitFor(() => {
      expect(result.current.stateError).toBeInstanceOf(WorkspaceIntegrationDisabledError);
    });
    queryClient.clear();
  });

  it('surfaces the detail message, not [object Object], when start fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) =>
      url === '/api/workspace/start'
        ? {
            ok: false,
            status: 404,
            json: async () => ({ detail: { code: 'coder_user_not_found', message: 'Coder user not found' } }),
          }
        : {
            ok: true,
            status: 200,
            json: async () => ({ id: '1', state: 'stopped', name: 'ws', username: 'u', base_url: '', agent: 'main' }),
          },
    ));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result } = renderHook(() => useWorkspace(), { wrapper });
    await waitFor(() => expect(result.current.workspaceState?.state).toBe('stopped'));
    act(() => result.current.startWorkspace());
    await waitFor(() => expect(result.current.isStartError).toBe(true));
    expect(result.current.startError?.message).toBe('Coder user not found');
    queryClient.clear();
  });
});
