import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import HistoryPanel from './HistoryPanel';

const version = { id: 'v1', pad_type: 'document', snapshot_reason: 'manual', created_at: '2026-10-22T12:00:00Z' };

function response(status: number, body: unknown) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

// Route the fetch stub by URL. With isolate: false, an async request leaked
// by another suite sharing this worker (e.g. FlashcardStudio's mount-time
// GET /api/review/queue, retried by api.get with backoff after unmount) can
// land inside these tests: unrouted, it consumes a mockResolvedValueOnce
// slot or becomes the "last call" and fails assertions here (CI 2026-12-15,
// PR #132). Foreign URLs get a harmless empty 200 and never touch the
// history mock queue; call-count assertions filter to history URLs.
type FetchImpl = (url: string, init?: RequestInit) => Promise<Response>;

function stubHistoryFetch(impl: FetchImpl) {
  const fetchMock = vi.fn((url: string, init?: RequestInit) =>
    String(url).startsWith('/api/pad/pad-1/versions')
      ? impl(String(url), init)
      : Promise.resolve(response(200, {})));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

const historyCalls = (fetchMock: ReturnType<typeof stubHistoryFetch>) =>
  fetchMock.mock.calls.filter(([url]) => String(url).startsWith('/api/pad/pad-1/versions'));

afterEach(() => vi.unstubAllGlobals());

describe('HistoryPanel', () => {
  it('shows a clear error instead of reporting a failed history request as empty', async () => {
    stubHistoryFetch(vi.fn().mockResolvedValue(response(503, { detail: 'Unavailable' })));

    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={vi.fn()} />);

    expect(await screen.findByRole('alert')).toHaveTextContent('history.loadErrorStatus');
    expect(screen.queryByText('history.emptySaved')).not.toBeInTheDocument();
  });

  it('reports a failed preview request without displaying an empty preview', async () => {
    stubHistoryFetch(vi.fn()
      .mockResolvedValueOnce(response(200, { versions: [version] }))
      .mockResolvedValueOnce(response(404, { detail: 'Missing' })));

    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /22\/10\/2026.*history\.reasonManual/ }));

    expect(await screen.findByRole('alert')).toHaveTextContent('history.previewErrorStatus');
    expect(screen.queryByText('editor.preview')).not.toBeInTheDocument();
  });

  it('does not report restore success when the server rejects it', async () => {
    const onRestore = vi.fn();
    stubHistoryFetch(vi.fn()
      .mockResolvedValueOnce(response(200, { versions: [version] }))
      .mockResolvedValueOnce(response(403, { detail: 'Forbidden' })));

    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={onRestore} />);
    fireEvent.click(await screen.findByTitle('history.restoreTitle'));
    fireEvent.click(screen.getByRole('button', { name: 'history.confirmRestore' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('history.restoreErrorStatus');
    await waitFor(() => expect(onRestore).not.toHaveBeenCalled());
  });

  it('blocks restore while the current document has an unsaved local state', async () => {
    const fetchMock = stubHistoryFetch(vi.fn().mockResolvedValue(response(200, { versions: [version] })));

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
    expect(historyCalls(fetchMock)).toHaveLength(1);
    expect(fetchMock).toHaveBeenCalledWith('/api/pad/pad-1/versions', expect.objectContaining({ credentials: 'include' }));
  });

  it('refreshes the document after a successful restore', async () => {
    const onRestore = vi.fn();
    const fetchMock = stubHistoryFetch(vi.fn()
      .mockResolvedValueOnce(response(200, { versions: [version] }))
      .mockResolvedValueOnce(response(200, { ok: true })));

    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={onRestore} />);
    fireEvent.click(await screen.findByTitle('history.restoreTitle'));
    fireEvent.click(screen.getByRole('button', { name: 'history.confirmRestore' }));

    await waitFor(() => expect(onRestore).toHaveBeenCalledOnce());
    expect(historyCalls(fetchMock).at(-1)).toEqual(['/api/pad/pad-1/versions/v1/restore', expect.objectContaining({ method: 'POST', credentials: 'include' })]);
  });

  it('keeps the history open and reports when the restored document cannot be reloaded', async () => {
    const onClose = vi.fn();
    const onRestore = vi.fn().mockRejectedValue(new Error('Restauration effectuée, mais rechargement impossible (503).'));
    stubHistoryFetch(vi.fn()
      .mockResolvedValueOnce(response(200, { versions: [version] }))
      .mockResolvedValueOnce(response(200, { ok: true })));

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
    const fetchMock = stubHistoryFetch(vi.fn()
      .mockResolvedValueOnce(response(200, { versions: [version, versionTwo] }))
      .mockReturnValueOnce(pendingRestore));

    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={onRestore} />);
    const restoreButtons = await screen.findAllByTitle('history.restoreTitle');
    fireEvent.click(restoreButtons[0]!);
    fireEvent.click(screen.getByRole('button', { name: 'history.confirmRestore' }));

    await waitFor(() => {
      expect(restoreButtons[0]).toBeDisabled();
      expect(restoreButtons[1]).toBeDisabled();
    });
    expect(historyCalls(fetchMock)).toHaveLength(2);
    finishRestore(response(200, { ok: true }));
    await waitFor(() => expect(onRestore).toHaveBeenCalledOnce());
  });

  it('asks before replacing the document and returns keyboard focus when cancelled', async () => {
    const fetchMock = stubHistoryFetch(vi.fn().mockResolvedValue(response(200, { versions: [version] })));
    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={vi.fn()} />);
    const trigger = await screen.findByRole('button', { name: /history\.restoreLabel/ });
    fireEvent.click(trigger);
    expect(screen.getByText(/history\.confirmDescription/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'history.cancel' })).toHaveFocus();
    expect(historyCalls(fetchMock)).toHaveLength(1);
    fireEvent.keyDown(screen.getByRole('region', { name: 'history.panelLabel' }), { key: 'Escape' });
    expect(screen.queryByRole('button', { name: 'history.confirmRestore' })).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('focuses its named close button and restores focus to its opener', () => {
    stubHistoryFetch(vi.fn().mockResolvedValue(response(200, { versions: [] })));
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
    stubHistoryFetch(vi.fn()
      .mockResolvedValueOnce(response(200, { versions: [version, secondVersion] }))
      .mockReturnValueOnce(new Promise<Response>(resolve => { finishFirst = resolve; }))
      .mockResolvedValueOnce(response(200, { data: { content: 'Selected preview' } })));
    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /22\/10\/2026.*history\.reasonManual/ }));
    fireEvent.click(screen.getByRole('button', { name: /21\/10\/2026.*history\.reasonManual/ }));
    expect(await screen.findByText('Selected preview')).toBeInTheDocument();
    finishFirst(response(200, { data: { content: 'Stale preview' } }));
    await waitFor(() => expect(screen.queryByText('Stale preview')).not.toBeInTheDocument());
    expect(screen.getByText('Selected preview')).toBeInTheDocument();
  });

  it('describes an empty saved version as empty instead of raw metadata', async () => {
    stubHistoryFetch(vi.fn()
      .mockResolvedValueOnce(response(200, { versions: [version] }))
      .mockResolvedValueOnce(response(200, { data: { content: '', format: 'markdown' } })));
    render(<HistoryPanel padId="pad-1" onClose={vi.fn()} onRestore={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /22\/10\/2026.*history\.reasonManual/ }));
    expect(await screen.findByText('history.emptyVersion')).toBeInTheDocument();
  });

});
