import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useWorkspace, WorkspaceIntegrationDisabledError } from './useWorkspace';


// useWorkspace gates on the app config: these suites exercise the enabled
// path, so /api/app/config answers coderEnabled: true and every other URL
// gets the workspace response under test.
const enabledConfig = {
  ok: true,
  status: 200,
  json: async () => ({
    coderUrl: 'https://coder.example.test', coderEnabled: true, ttydUrl: '',
    posthogKey: '', posthogHost: '', devMode: false, registrationContactEmail: '',
  }),
};
const withEnabledConfig = (workspaceResponse: unknown) =>
  vi.fn().mockImplementation(async (url: string) =>
    url === '/api/app/config' ? enabledConfig : workspaceResponse,
  );

describe('useWorkspace optional Coder response', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('stops polling once the optional integration is disabled', async () => {
    vi.useFakeTimers();
    const fetchMock = withEnabledConfig({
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
    // Flush React Query notifications for config, then workspace state.
    await vi.waitFor(async () => {
      await act(async () => { await vi.advanceTimersByTimeAsync(10); });
      expect(result.current.stateError).toBeInstanceOf(WorkspaceIntegrationDisabledError);
    });
    // Cross the normal five-second polling interval without sleeping.
    await act(async () => { await vi.advanceTimersByTimeAsync(5_500); });

    const workspaceCalls = fetchMock.mock.calls.filter(
      ([url]) => url === '/api/workspace/state',
    );
    expect(workspaceCalls).toHaveLength(1);
    unmount();
    queryClient.clear();
  });

  it.each([
    ['FastAPI object detail', { code: 'workspace_integration_disabled', message: 'Workspace management is not configured on this Alcove instance.' }],
    ['string detail', 'Workspace management is not configured on this Alcove instance.'],
    ['code with reworded message', { code: 'workspace_integration_disabled', message: 'Gestion des espaces indisponible.' }],
  ])('recognizes a disabled workspace from %s', async (_label, detail) => {
    vi.stubGlobal('fetch', withEnabledConfig({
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
      url === '/api/app/config'
        ? enabledConfig
        : url === '/api/workspace/start'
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

  it('never calls /api/workspace/state when the app config says Coder is disabled', async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) =>
      url === '/api/app/config'
        ? {
            ok: true,
            status: 200,
            json: async () => ({
              coderUrl: '', coderEnabled: false, ttydUrl: '', posthogKey: '',
              posthogHost: '', devMode: false, registrationContactEmail: '',
            }),
          }
        : { ok: false, status: 503, json: async () => ({ detail: { code: 'workspace_integration_disabled', message: 'x' } }) },
    );
    vi.stubGlobal('fetch', fetchMock);
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result } = renderHook(() => useWorkspace(), { wrapper });
    await waitFor(() => {
      expect(result.current.stateError).toBeInstanceOf(WorkspaceIntegrationDisabledError);
    });
    expect(result.current.isLoadingState).toBe(false);
    // Start/stop are gated too: no request that can only answer 503.
    act(() => result.current.startWorkspace());
    await waitFor(() => expect(result.current.isStartError).toBe(true));
    expect(result.current.startError).toBeInstanceOf(WorkspaceIntegrationDisabledError);
    const workspaceCalls = fetchMock.mock.calls.filter(
      ([url]) => typeof url === 'string' && url.startsWith('/api/workspace/'),
    );
    expect(workspaceCalls).toHaveLength(0);
    queryClient.clear();
  });

  it('still probes /api/workspace/state when the config says Coder is enabled', async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) =>
      url === '/api/app/config'
        ? {
            ok: true,
            status: 200,
            json: async () => ({
              coderUrl: 'https://coder.example.test', coderEnabled: true, ttydUrl: '',
              posthogKey: '', posthogHost: '', devMode: false, registrationContactEmail: '',
            }),
          }
        : {
            ok: true,
            status: 200,
            json: async () => ({ id: '1', state: 'running', name: 'ws', username: 'u', base_url: '', agent: 'main' }),
          },
    );
    vi.stubGlobal('fetch', fetchMock);
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result } = renderHook(() => useWorkspace(), { wrapper });
    await waitFor(() => expect(result.current.workspaceState?.state).toBe('running'));
    expect(fetchMock.mock.calls.some(([url]) => url === '/api/workspace/state')).toBe(true);
    queryClient.clear();
  });
});
