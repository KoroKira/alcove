import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import HistoryPanel from './HistoryPanel';

const version = { id: 'v1', pad_type: 'document', snapshot_reason: 'manual', created_at: '2026-10-22T12:00:00Z' };

const versionsUrl = '/api/pad/pad-1/versions';
const previewUrl = '/api/pad/pad-1/versions/v1';
const restoreUrl = '/api/pad/pad-1/versions/v1/restore';

function response(status: number, body: unknown) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

interface FetchRoute {
  method?: string;
  url: string;
  respond: () => Response | Promise<Response>;
}

/**
 * Route fetch by URL + method instead of by call order.
 *
 * The old `mockResolvedValueOnce` chains assumed HistoryPanel is the only
 * caller of the global fetch, in exact order. Vitest runs with
 * `isolate: false`, so a stray async call from another suite (e.g. an
 * api.get retry backoff timer, 300/600 ms, still pending after its test
 * ended; concretely FlashcardStudio mount-time GET /api/review/queue,
 * PR #132) can land inside one of these tests under CI load: it either steals
 * a stubbed response meant for versions/restore, or hits the exhausted mock,
 * which returns `undefined` and crashes the API client on `response.status`
 * ("Cannot read properties of undefined (reading 'status')", seen on the
 * #125/#126 CIs). Routing by URL makes call order irrelevant, and any
 * unexpected call gets a healthy default response instead of `undefined`,
 * so it can neither steal a routed response nor crash the client.
 * HistoryPanel itself only ever calls the versions/preview/restore URLs
 * below (retries: 0, no polling), so assertions on those routes stay exact.
 */
function stubFetch(routes: FetchRoute[]) {
  const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      const method = (init?.method
        ?? (typeof input !== 'string' && !(input instanceof URL) ? input.method : 'GET')).toUpperCase();
      const route = routes.find(r => r.url === url && (r.method ?? 'GET') === method);
      if (route) return Promise.resolve(route.respond());
      return Promise.resolve(response(200, { versions: [version], ok: true, data: { content: '' } }));
    },
  );
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function callsTo(fetchMock: ReturnType<typeof stubFetch>, url: string) {
  return fetchMock.mock.calls.filter(([input]) => input === url).length;
}

afterEach(() => vi.unstubAllGlobals());

describe('HistoryPanel', () => {
  it('shows a clear error instead of reporting a failed history request as empty', async () => {
    stubFetch([{ url: versionsUrl, respond: () => response(503, { detail: 'Unavailable' }) }]);

    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={vi.fn()} />);

    expect(await screen.findByRole('alert')).toHaveTextContent('history.loadErrorStatus');
    expect(screen.queryByText('history.emptySaved')).not.toBeInTheDocument();
  });

  it('reports a failed preview request without displaying an empty preview', async () => {
    stubFetch([
      { url: versionsUrl, respond: () => response(200, { versions: [version] }) },
      { url: previewUrl, respond: () => response(404, { detail: 'Missing' }) },
    ]);

    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /22\/10\/2026.*history\.reasonManual/ }));

    expect(await screen.findByRole('alert')).toHaveTextContent('history.previewErrorStatus');
    expect(screen.queryByText('editor.preview')).not.toBeInTheDocument();
  });

  it('does not report restore success when the server rejects it', async () => {
    const onRestore = vi.fn();
    stubFetch([
      { url: versionsUrl, respond: () => response(200, { versions: [version] }) },
      { method: 'POST', url: restoreUrl, respond: () => response(403, { detail: 'Forbidden' }) },
    ]);

    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={onRestore} />);
    fireEvent.click(await screen.findByTitle('history.restoreTitle'));
    fireEvent.click(screen.getByRole('button', { name: 'history.confirmRestore' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('history.restoreErrorStatus');
    await waitFor(() => expect(onRestore).not.toHaveBeenCalled());
  });

  it('blocks restore while the current document has an unsaved local state', async () => {
    const fetchMock = stubFetch([
      { url: versionsUrl, respond: () => response(200, { versions: [version] }) },
    ]);

    render(<HistoryPanel
      padId="pad-1"
      onClose={vi.fn()}
      onRestore={vi.fn()}
      canRestore={false}
      restoreBlockedReason="Attends la fin de la sauvegarde."
    />);

    expect(await screen.findByRole('status')).toHaveTextContent('Attends la fin de la sauvegarde.');
    const restoreButton = await screen.findByTitle('history.restoreTitle');
    expect(restoreButton).toBeDisabled();
    fireEvent.click(restoreButton);
    expect(callsTo(fetchMock, versionsUrl)).toBe(1);
    expect(callsTo(fetchMock, restoreUrl)).toBe(0);
    expect(fetchMock).toHaveBeenCalledWith('/api/pad/pad-1/versions', expect.objectContaining({ credentials: 'include' }));
  });

  it('refreshes the document after a successful restore', async () => {
    const onRestore = vi.fn();
    const fetchMock = stubFetch([
      { url: versionsUrl, respond: () => response(200, { versions: [version] }) },
      { method: 'POST', url: restoreUrl, respond: () => response(200, { ok: true }) },
    ]);

    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={onRestore} />);
    fireEvent.click(await screen.findByTitle('history.restoreTitle'));
    fireEvent.click(screen.getByRole('button', { name: 'history.confirmRestore' }));

    await waitFor(() => expect(onRestore).toHaveBeenCalledOnce());
    expect(callsTo(fetchMock, versionsUrl)).toBe(1);
    expect(callsTo(fetchMock, restoreUrl)).toBe(1);
    expect(fetchMock).toHaveBeenCalledWith('/api/pad/pad-1/versions/v1/restore', expect.objectContaining({ method: 'POST', credentials: 'include' }));
  });

  it('keeps the history open and reports when the restored document cannot be reloaded', async () => {
    const onClose = vi.fn();
    const onRestore = vi.fn().mockRejectedValue(new Error('Restauration effectuée, mais rechargement impossible (503).'));
    stubFetch([
      { url: versionsUrl, respond: () => response(200, { versions: [version] }) },
      { method: 'POST', url: restoreUrl, respond: () => response(200, { ok: true }) },
    ]);

    render(<HistoryPanel padId="pad-1" onClose={onClose} onRestore={onRestore} />);
    fireEvent.click(await screen.findByTitle('history.restoreTitle'));
    fireEvent.click(screen.getByRole('button', { name: 'history.confirmRestore' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Restauration effectuée, mais rechargement impossible (503).');
    expect(onClose).not.toHaveBeenCalled();
    expect(onRestore).toHaveBeenCalledOnce();
  });

  it('disables other versions while one restore request is in progress', async () => {
    const versionTwo = { ...version, id: 'v2', created_at: '2026-10-21T12:00:00Z' };
    let finishRestore!: (value: Response) => void;
    const pendingRestore = new Promise<Response>(resolve => { finishRestore = resolve; });
    const onRestore = vi.fn();
    const fetchMock = stubFetch([
      { url: versionsUrl, respond: () => response(200, { versions: [version, versionTwo] }) },
      { method: 'POST', url: restoreUrl, respond: () => pendingRestore },
    ]);

    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={onRestore} />);
    const restoreButtons = await screen.findAllByTitle('history.restoreTitle');
    fireEvent.click(restoreButtons[0]!);
    fireEvent.click(screen.getByRole('button', { name: 'history.confirmRestore' }));

    await waitFor(() => {
      expect(restoreButtons[0]).toBeDisabled();
      expect(restoreButtons[1]).toBeDisabled();
    });
    expect(callsTo(fetchMock, versionsUrl)).toBe(1);
    expect(callsTo(fetchMock, restoreUrl)).toBe(1);
    finishRestore(response(200, { ok: true }));
    await waitFor(() => expect(onRestore).toHaveBeenCalledOnce());
  });

  it('asks before replacing the document and returns keyboard focus when cancelled', async () => {
    const fetchMock = stubFetch([
      { url: versionsUrl, respond: () => response(200, { versions: [version] }) },
    ]);
    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={vi.fn()} />);
    const trigger = await screen.findByRole('button', { name: /history\.restoreLabel/ });
    fireEvent.click(trigger);
    expect(screen.getByText(/history\.confirmDescription/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'history.cancel' })).toHaveFocus();
    expect(callsTo(fetchMock, versionsUrl)).toBe(1);
    expect(callsTo(fetchMock, restoreUrl)).toBe(0);
    fireEvent.keyDown(screen.getByRole('region', { name: 'history.panelLabel' }), { key: 'Escape' });
    expect(screen.queryByRole('button', { name: 'history.confirmRestore' })).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('focuses its named close button and restores focus to its opener', () => {
    stubFetch([{ url: versionsUrl, respond: () => response(200, { versions: [] }) }]);
    const opener = document.createElement('button');
    document.body.appendChild(opener);
    opener.focus();
    const { unmount } = render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'history.closeLabel' })).toHaveFocus();
    unmount();
    expect(opener).toHaveFocus();
    opener.remove();
  });

  it('ignores a late preview response after selecting another version', async () => {
    const secondVersion = { ...version, id: 'v2', created_at: '2026-10-21T12:00:00Z' };
    let finishFirst!: (value: Response) => void;
    stubFetch([
      { url: versionsUrl, respond: () => response(200, { versions: [version, secondVersion] }) },
      { url: previewUrl, respond: () => new Promise<Response>(resolve => { finishFirst = resolve; }) },
      { url: '/api/pad/pad-1/versions/v2', respond: () => response(200, { data: { content: 'Selected preview' } }) },
    ]);
    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /22\/10\/2026.*history\.reasonManual/ }));
    fireEvent.click(screen.getByRole('button', { name: /21\/10\/2026.*history\.reasonManual/ }));
    expect(await screen.findByText('Selected preview')).toBeInTheDocument();
    finishFirst(response(200, { data: { content: 'Stale preview' } }));
    await waitFor(() => expect(screen.queryByText('Stale preview')).not.toBeInTheDocument());
    expect(screen.getByText('Selected preview')).toBeInTheDocument();
  });

  it('describes an empty saved version as empty instead of raw metadata', async () => {
    stubFetch([
      { url: versionsUrl, respond: () => response(200, { versions: [version] }) },
      { url: previewUrl, respond: () => response(200, { data: { content: '', format: 'markdown' } }) },
    ]);
    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /22\/10\/2026.*history\.reasonManual/ }));
    expect(await screen.findByText('history.emptyVersion')).toBeInTheDocument();
  });


  it('shows a line diff against the previous version and restores from the diff view', async () => {
    const older = { ...version, id: 'v0', created_at: '2026-10-21T12:00:00Z' };
    const onRestore = vi.fn();
    stubFetch([
      { url: versionsUrl, respond: () => response(200, { versions: [version, older] }) },
      { url: previewUrl, respond: () => response(200, { data: { content: 'alpha\nBETA\ngamma' } }) },
      { url: '/api/pad/pad-1/versions/v0', respond: () => response(200, { data: { content: 'alpha\nbeta\ngamma' } }) },
      { method: 'POST', url: restoreUrl, respond: () => response(200, { ok: true }) },
    ]);
    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={onRestore} />);
    fireEvent.click(await screen.findByRole('button', { name: /22\/10\/2026.*history\.reasonManual/ }));

    expect(await screen.findByText(/history\.diffTitle/)).toBeInTheDocument();
    expect(screen.getByText(/history\.diffAddedLines/)).toBeInTheDocument();
    expect(screen.getByText(/history\.diffRemovedLines/)).toBeInTheDocument();
    expect(screen.getByLabelText('history.diffAdded: BETA')).toBeInTheDocument();
    expect(screen.getByLabelText('history.diffRemoved: beta')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'history.diffTab' })).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(screen.getByRole('button', { name: 'history.previewTab' }));
    expect(screen.getByText(/alpha/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'history.diffTab' }));

    fireEvent.click(screen.getByRole('button', { name: /history\.restoreTitle/ }));
    fireEvent.click(screen.getByRole('button', { name: 'history.confirmRestore' }));
    await waitFor(() => expect(onRestore).toHaveBeenCalledOnce());
  });

  it('summarises canvas changes element by element', async () => {
    const canvasVersion = { ...version, pad_type: 'canvas' };
    const older = { ...canvasVersion, id: 'v0', created_at: '2026-10-21T12:00:00Z' };
    stubFetch([
      { url: versionsUrl, respond: () => response(200, { versions: [canvasVersion, older] }) },
      { url: previewUrl, respond: () => response(200, { data: { elements: [
        { id: 'r1', type: 'rectangle', x: 40 },
        { id: 't1', type: 'text', text: 'Nouveau titre' },
      ] } }) },
      { url: '/api/pad/pad-1/versions/v0', respond: () => response(200, { data: { elements: [
        { id: 'r1', type: 'rectangle', x: 0 },
        { id: 'e1', type: 'ellipse', x: 1 },
      ] } }) },
    ]);
    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /22\/10\/2026.*history\.reasonManual/ }));

    expect(await screen.findByText(/history\.diffElementsAdded/)).toBeInTheDocument();
    expect(screen.getByText(/history\.diffElementsRemoved/)).toBeInTheDocument();
    expect(screen.getByText(/history\.diffElementsModified/)).toBeInTheDocument();
    expect(screen.getByText('Nouveau titre')).toBeInTheDocument();
  });

  it('navigates between versions with the arrow keys', async () => {
    const older = { ...version, id: 'v0', created_at: '2026-10-21T12:00:00Z' };
    stubFetch([
      { url: versionsUrl, respond: () => response(200, { versions: [version, older] }) },
      { url: previewUrl, respond: () => response(200, { data: { content: 'newer' } }) },
      { url: '/api/pad/pad-1/versions/v0', respond: () => response(200, { data: { content: 'older' } }) },
    ]);
    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={vi.fn()} />);
    const newest = await screen.findByRole('button', { name: /22\/10\/2026.*history\.reasonManual/ });
    const oldest = screen.getByRole('button', { name: /21\/10\/2026.*history\.reasonManual/ });
    newest.focus();
    fireEvent.keyDown(newest, { key: 'ArrowDown' });
    expect(oldest).toHaveFocus();
    expect(await screen.findByText('history.diffFirstVersion')).toBeInTheDocument();
    expect(screen.getByText('older')).toBeInTheDocument();
    fireEvent.keyDown(oldest, { key: 'ArrowUp' });
    expect(newest).toHaveFocus();
    expect(await screen.findByText(/history\.diffTitle/)).toBeInTheDocument();
    fireEvent.keyDown(newest, { key: 'End' });
    expect(oldest).toHaveFocus();
  });
});
