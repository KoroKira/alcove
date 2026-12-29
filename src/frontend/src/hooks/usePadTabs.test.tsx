import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SharingPolicy, usePadTabs } from './usePadTabs';
import i18n from '../i18n';

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}

function response(data: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => data } as Response;
}

const existingPad = {
  id: 'pad-existing',
  display_name: 'Note existante',
  owner_id: 'user-1',
  sharing_policy: SharingPolicy.PRIVATE,
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
  pad_type: 'document',
};

const createdPad = {
  id: 'pad-created',
  display_name: 'New document',
  owner_id: 'user-1',
  sharing_policy: SharingPolicy.PRIVATE,
  created_at: '2026-10-24T00:00:00Z',
  updated_at: '2026-10-24T00:00:00Z',
  pad_type: 'document',
};

function makeWrapper() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity, refetchOnWindowFocus: false } },
  });
  const wrapper = ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  return { queryClient, wrapper };
}

afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); });

describe('usePadTabs pad creation', () => {
  it('keeps folders visible and selects the created document through server confirmation', async () => {
    const create = deferred<Response>();
    const serverPads = [existingPad];
    const fetchMock = vi.fn((input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith('/api/users/me')) {
        return Promise.resolve(response({
          pads: serverPads,
          folders: ['Projects'],
          last_selected_pad: 'pad-existing',
        }));
      }
      if (url.startsWith('/api/pad/index')) {
        return Promise.resolve(response({ items: serverPads, next_cursor: null, has_more: false }));
      }
      if (url === '/api/pad/new') return create.promise;
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);
    const { queryClient, wrapper } = makeWrapper();
    const { result, unmount } = renderHook(() => usePadTabs(true), { wrapper });

    await waitFor(() => expect(result.current.tabs.map(tab => tab.id)).toEqual(['pad-existing']));
    expect(result.current.folders).toEqual(['Projects']);

    act(() => result.current.createNewDocument());
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/pad/new',
      expect.objectContaining({ method: 'POST' }),
    ));

    const tempId = result.current.selectedTabId;
    expect(tempId).toMatch(/^temp-/);
    expect(result.current.folders).toEqual(['Projects']);
    expect(JSON.parse(String(fetchMock.mock.calls.find(([url]) => String(url) === '/api/pad/new')?.[1]?.body)))
      .toEqual({ pad_type: 'document', locale: i18n.language, display_name: 'New document' });

    serverPads.push(createdPad);
    await act(async () => {
      create.resolve(response(createdPad));
      await create.promise;
    });

    await waitFor(() => expect(result.current.tabs.some(tab => tab.id === 'pad-created')).toBe(true));
    expect(result.current.selectedTabId).toBe('pad-created');
    expect(result.current.folders).toEqual(['Projects']);

    unmount();
    queryClient.clear();
  });

  it('keeps the created canvas selected when the refetched index page is stale (#348)', async () => {
    // Paginated boot: the index page is scratch-first and can lag a
    // creation. The selection must stay on the new canvas instead of
    // bouncing back to tabs[0] (Scratch) on the post-create refetch.
    const scratchPad = { ...existingPad, id: 'pad-scratch', display_name: 'Scratch', is_scratch: true };
    const canvasPad = { ...createdPad, id: 'pad-canvas', display_name: 'Drawing page', pad_type: 'canvas' };
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith('/api/users/me')) {
        return Promise.resolve(response({
          pads: [scratchPad], folders: [], last_selected_pad: 'pad-scratch',
        }));
      }
      if (url.startsWith('/api/pad/index')) {
        // Stale page: the created canvas never appears here.
        return Promise.resolve(response({ items: [scratchPad], next_cursor: null, has_more: false }));
      }
      if (url === '/api/pad/new') return Promise.resolve(response(canvasPad));
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);
    const { queryClient, wrapper } = makeWrapper();
    const { result, unmount } = renderHook(() => usePadTabs(true), { wrapper });

    await waitFor(() => expect(result.current.selectedTabId).toBe('pad-scratch'));
    await act(async () => { await result.current.createNewPadAsync(); });
    await waitFor(() => expect(result.current.selectedTabId).toBe('pad-canvas'));
    // Let the onSettled refetch land with its stale page.
    await act(async () => { await new Promise(r => setTimeout(r, 50)); });
    expect(result.current.selectedTabId).toBe('pad-canvas');

    unmount();
    queryClient.clear();
  });

  it('removes the optimistic pad and restores selection when creation fails', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith('/api/users/me')) {
        return response({ pads: [existingPad], folders: ['Projects'], last_selected_pad: 'pad-existing' });
      }
      if (url.startsWith('/api/pad/index')) {
        return Promise.resolve(response({ items: [existingPad], next_cursor: null, has_more: false }));
      }
      if (url === '/api/pad/new') return response({ detail: 'Creation failed' }, 503);
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);
    const { queryClient, wrapper } = makeWrapper();
    const { result, unmount } = renderHook(() => usePadTabs(true), { wrapper });

    await waitFor(() => expect(result.current.selectedTabId).toBe('pad-existing'));
    await act(async () => {
      await expect(result.current.createNewDocumentAsync()).rejects.toThrow('Creation failed');
    });

    await waitFor(() => expect(result.current.tabs.map(tab => tab.id)).toEqual(['pad-existing']));
    expect(result.current.selectedTabId).toBe('pad-existing');
    expect(result.current.folders).toEqual(['Projects']);

    unmount();
    queryClient.clear();
  });

  it('preserves the folder list and selects the daily note', async () => {
    const dailyPad = {
      id: 'pad-daily',
      display_name: '2026-10-24',
      owner_id: 'user-1',
      sharing_policy: SharingPolicy.PRIVATE,
      created_at: '2026-10-24T00:00:00Z',
      updated_at: '2026-10-24T00:00:00Z',
      pad_type: 'document',
      folder: 'Journal',
    };
    const serverPads = [existingPad];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith('/api/users/me')) {
        return response({ pads: serverPads, folders: ['Projects', 'Journal'], last_selected_pad: 'pad-existing' });
      }
      if (url.startsWith('/api/pad/index')) {
        return Promise.resolve(response({ items: serverPads, next_cursor: null, has_more: false }));
      }
      if (url === '/api/pad/daily') return response(dailyPad);
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);
    const { queryClient, wrapper } = makeWrapper();
    const { result, unmount } = renderHook(() => usePadTabs(true), { wrapper });

    await waitFor(() => expect(result.current.folders).toEqual(['Projects', 'Journal']));
    serverPads.push(dailyPad);
    await act(async () => { await result.current.createDailyNote(); });

    await waitFor(() => expect(result.current.tabs.some(tab => tab.id === 'pad-daily')).toBe(true));
    expect(result.current.selectedTabId).toBe('pad-daily');
    expect(result.current.folders).toEqual(['Projects', 'Journal']);

    unmount();
    queryClient.clear();
  });

  it('creates the pad in the selected workspace (#62 strict)', async () => {
    localStorage.setItem('alcove-workspace-scope', 'ws-42');
    const fetchMock = vi.fn((input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith('/api/users/me')) {
        return Promise.resolve(response({ pads: [existingPad], folders: [], last_selected_pad: 'pad-existing' }));
      }
      if (url.startsWith('/api/pad/index')) {
        return Promise.resolve(response({ items: [existingPad], next_cursor: null, has_more: false }));
      }
      if (url === '/api/pad/new') return Promise.resolve(response(createdPad));
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);
    const { queryClient, wrapper } = makeWrapper();
    const { result, unmount } = renderHook(() => usePadTabs(true), { wrapper });
    await waitFor(() => expect(result.current.tabs.map(tab => tab.id)).toEqual(['pad-existing']));
    await act(async () => { await result.current.createNewDocumentAsync(); });
    const body = JSON.parse(String(fetchMock.mock.calls.find(([url]) => String(url) === '/api/pad/new')?.[1]?.body));
    expect(body).toEqual({ pad_type: 'document', locale: i18n.language, display_name: 'New document', workspace_id: 'ws-42' });
    unmount();
    queryClient.clear();
  });

  it('creates a document titled upfront in the selected workspace (Cmd+K create-from-search)', async () => {
    localStorage.setItem('alcove-workspace-scope', 'ws-42');
    const titledPad = { ...createdPad, display_name: 'Idée marmotte' };
    const fetchMock = vi.fn((input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith('/api/users/me')) {
        return Promise.resolve(response({ pads: [existingPad], folders: [], last_selected_pad: 'pad-existing' }));
      }
      if (url.startsWith('/api/pad/index')) {
        return Promise.resolve(response({ items: [existingPad], next_cursor: null, has_more: false }));
      }
      if (url === '/api/pad/new') return Promise.resolve(response(titledPad));
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);
    const { queryClient, wrapper } = makeWrapper();
    const { result, unmount } = renderHook(() => usePadTabs(true), { wrapper });
    await waitFor(() => expect(result.current.tabs.map(tab => tab.id)).toEqual(['pad-existing']));
    await act(async () => { await result.current.createDocumentWithTitleAsync('Idée marmotte'); });
    const body = JSON.parse(String(fetchMock.mock.calls.find(([url]) => String(url) === '/api/pad/new')?.[1]?.body));
    expect(body).toEqual({ pad_type: 'document', locale: i18n.language, display_name: 'Idée marmotte', workspace_id: 'ws-42' });
    expect(result.current.selectedTabId).toBe('pad-created');
    expect(result.current.tabs.find(tab => tab.id === 'pad-created')?.title).toBe('Idée marmotte');
    unmount();
    queryClient.clear();
  });
});

describe('usePadTabs honest failure feedback', () => {
  // Every optimistic mutation that rolls back must announce it: a silent
  // rollback reads as "the app ignored me", a fake success is worse.
  async function setup(fail: (url: string, init?: RequestInit) => Response | Promise<Response> | null) {
    const { ToastProvider } = await import('../ui/primitives');
    const serverPads = [{ ...existingPad }];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith('/api/users/me')) {
        return response({ pads: serverPads, folders: [], last_selected_pad: 'pad-existing' });
      }
      if (url.startsWith('/api/pad/index')) {
        return response({ items: serverPads, next_cursor: null, has_more: false });
      }
      if (url.startsWith('/api/pad/index')) {
        return Promise.resolve(response({ items: serverPads, next_cursor: null, has_more: false }));
      }
      const forced = fail(url, init);
      if (forced) return forced;
      if (init?.method === 'DELETE') {
        const id = url.split('/').pop();
        const idx = serverPads.findIndex(p => p.id === id);
        if (idx >= 0) serverPads.splice(idx, 1);
      }
      return response({});
    });
    vi.stubGlobal('fetch', fetchMock);
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false, gcTime: Infinity, refetchOnWindowFocus: false } },
    });
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}><ToastProvider>{children}</ToastProvider></QueryClientProvider>
    );
    const rendered = renderHook(() => usePadTabs(true), { wrapper });
    await waitFor(() => expect(rendered.result.current.tabs.map(t => t.id)).toContain('pad-existing'));
    return { ...rendered, queryClient, serverPads };
  }

  const toastText = () => document.querySelector('.ap-toast__message')?.textContent ?? '';

  it('announces a failed rename with the server reason and rolls the title back', async () => {
    const { result, unmount, queryClient } = await setup(url =>
      url.endsWith('/rename') ? response({ detail: 'Nom déjà pris' }, 409) : null);
    act(() => result.current.renamePad({ padId: 'pad-existing', newName: 'Nouveau' }));
    await waitFor(() => expect(toastText()).toContain('sidebar.padRenameFailed'));
    expect(toastText()).toContain('Nom déjà pris');
    await waitFor(() => expect(result.current.tabs[0]?.title).toBe('Note existante'));
    unmount(); queryClient.clear();
  });

  it.each([
    ['delete', 'sidebar.padDeleteFailed', (r: ReturnType<typeof usePadTabs>) => r.deletePad('pad-existing')],
    ['tags', 'sidebar.padTagsFailed', (r: ReturnType<typeof usePadTabs>) => r.updateTags({ padId: 'pad-existing', tags: ['x'] })],
    ['folder', 'sidebar.padFolderFailed', (r: ReturnType<typeof usePadTabs>) => r.updateFolder({ padId: 'pad-existing', folder: 'Projets' })],
    ['sharing', 'sidebar.padSharingFailed', (r: ReturnType<typeof usePadTabs>) => r.updateSharingPolicy({ padId: 'pad-existing', policy: 'public' })],
    ['theme', 'sidebar.padThemeFailed', (r: ReturnType<typeof usePadTabs>) => r.updateTheme({ padId: 'pad-existing', theme: 'dark' })],
  ])('announces a failed %s instead of rolling back silently', async (_name, key, run) => {
    const { result, unmount, queryClient } = await setup(url =>
      url.startsWith('/api/users/me') ? null : response({}, 500));
    act(() => run(result.current));
    await waitFor(() => expect(toastText()).toContain(key));
    expect(toastText()).toContain('HTTP 500');
    await waitFor(() => expect(result.current.tabs.map(t => t.id)).toContain('pad-existing'));
    unmount(); queryClient.clear();
  });

  it('announces a failed creation', async () => {
    const { result, unmount, queryClient } = await setup(url =>
      url === '/api/pad/new' ? response({ detail: 'Quota atteint' }, 403) : null);
    act(() => result.current.createNewDocument());
    await waitFor(() => expect(toastText()).toContain('sidebar.padCreateFailed'));
    expect(toastText()).toContain('Quota atteint');
    unmount(); queryClient.clear();
  });

  it('announces a failed daily note (HTTP and network) and keeps the selection', async () => {
    const http = await setup(url => url === '/api/pad/daily' ? response({}, 500) : null);
    await act(async () => { await http.result.current.createDailyNote(); });
    await waitFor(() => expect(toastText()).toContain('sidebar.dailyNoteFailed'));
    expect(http.result.current.selectedTabId).toBe('pad-existing');
    http.unmount(); http.queryClient.clear();
    document.body.innerHTML = '';

    const net = await setup(url => {
      if (url === '/api/pad/daily') throw new Error('Failed to fetch');
      return null;
    });
    await act(async () => { await net.result.current.createDailyNote(); });
    await waitFor(() => expect(toastText()).toContain('sidebar.dailyNoteFailed'));
    expect(toastText()).toContain('Failed to fetch');
    net.unmount(); net.queryClient.clear();
  });

  it('bulk delete awaits every deletion, reports failures, and never toasts per pad', async () => {
    const { result, unmount, queryClient, serverPads } = await setup(url =>
      url === '/api/pad/pad-b' ? response({ detail: 'Pad verrouillé' }, 409) : null);
    serverPads.push(
      { ...existingPad, id: 'pad-a', display_name: 'A' },
      { ...existingPad, id: 'pad-b', display_name: 'B' },
      { ...existingPad, id: 'pad-c', display_name: 'C' },
    );
    act(() => { void result.current.refetchTabs(); });
    await waitFor(() => expect(result.current.tabs).toHaveLength(4));

    let outcome: Awaited<ReturnType<typeof result.current.deletePadsBulk>> | undefined;
    await act(async () => { outcome = await result.current.deletePadsBulk(['pad-a', 'pad-b', 'pad-c']); });

    expect(outcome?.deletedIds).toEqual(['pad-a', 'pad-c']);
    expect(outcome?.failures).toEqual([{ padId: 'pad-b', reason: 'Pad verrouillé' }]);
    // No per-pad error toast: the caller announces the summary once.
    expect(document.querySelector('.ap-toast')).toBeNull();
    await waitFor(() => expect(result.current.tabs.map(t => t.id).sort()).toEqual(['pad-b', 'pad-existing']));
    unmount(); queryClient.clear();
  });

  it('announces identical burst failures once (bulk tags)', async () => {
    const { result, unmount, queryClient } = await setup(url =>
      url.endsWith('/tags') ? response({}, 500) : null);
    act(() => {
      result.current.updateTags({ padId: 'pad-existing', tags: ['x'] });
      result.current.updateTags({ padId: 'pad-existing', tags: ['y'] });
    });
    await waitFor(() => expect(toastText()).toContain('sidebar.padTagsFailed'));
    expect(document.querySelectorAll('.ap-toast')).toHaveLength(1);
    unmount(); queryClient.clear();
  });
});

describe('usePadTabs folder creation (#346)', () => {
  it('creates a drawing page born in the folder and its explicit workspace', async () => {
    // A different workspace filter is active: the explicit folder
    // home must win over the filter, never leak into another space.
    localStorage.setItem('alcove-workspace-scope', 'ws-filter');
    const created = {
      ...createdPad, id: 'pad-drawing', display_name: 'Drawing page',
      pad_type: 'canvas', folder: 'Projects', workspace_id: 'ws-home',
    };
    const serverPads: unknown[] = [existingPad];
    const fetchMock = vi.fn((input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith('/api/users/me')) {
        return Promise.resolve(response({
          pads: serverPads, folders: ['Projects'], last_selected_pad: 'pad-existing',
        }));
      }
      if (url.startsWith('/api/pad/index')) {
        return Promise.resolve(response({ items: serverPads, next_cursor: null, has_more: false }));
      }
      if (url === '/api/pad/new') return Promise.resolve(response(created));
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);
    const { queryClient, wrapper } = makeWrapper();
    const { result, unmount } = renderHook(() => usePadTabs(true), { wrapper });
    await waitFor(() => expect(result.current.tabs.map(tab => tab.id)).toEqual(['pad-existing']));

    serverPads.push(created);
    let tab: Awaited<ReturnType<typeof result.current.createCanvasInFolderAsync>> | undefined;
    await act(async () => {
      tab = await result.current.createCanvasInFolderAsync('Projects', 'ws-home');
    });

    const body = JSON.parse(String(
      fetchMock.mock.calls.find(([url]) => String(url) === '/api/pad/new')?.[1]?.body,
    ));
    expect(body).toEqual({
      pad_type: 'canvas',
      locale: i18n.language,
      display_name: 'Drawing page',
      folder: 'Projects',
      workspace_id: 'ws-home',
    });
    expect(tab).toMatchObject({ id: 'pad-drawing', folder: 'Projects', workspaceId: 'ws-home' });
    await waitFor(() => expect(result.current.selectedTabId).toBe('pad-drawing'));
    expect(result.current.tabs.find(t => t.id === 'pad-drawing'))
      .toMatchObject({ folder: 'Projects', workspaceId: 'ws-home' });

    unmount();
    queryClient.clear();
  });
});

it('retries folder pagination, folds duplicates and keeps dotless i distinct', async () => {
  let failed = false;
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.startsWith('/api/users/me')) return response({
      pads: [existingPad], folders: ['Straße', 'i'], folders_total: 4,
      folders_has_more: true, folders_next_cursor: 'abc',
    });
    if (url === '/api/users/folders?limit=100&cursor=abc') {
      if (!failed) {
        failed = true;
        return response({}, 500);
      }
      return response({ folders: ['STRASSE', 'ı', 'B'], total: 4, has_more: false });
    }
    return response({ items: [existingPad], has_more: false });
  }));
  const { wrapper } = makeWrapper();
  const { result } = renderHook(() => usePadTabs(true), { wrapper });
  await waitFor(() => expect(result.current.foldersCursor).toBe('abc'));
  await act(async () => result.current.loadMoreFolders());
  expect(result.current.foldersFailed).toBe(true);
  await act(async () => result.current.loadMoreFolders());
  await waitFor(() => expect(result.current.foldersCursor).toBeNull());
  expect(result.current.folders).toEqual(['Straße', 'i', 'ı', 'B']);
  expect(result.current.foldersFailed).toBe(false);
});
