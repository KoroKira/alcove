import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, expect, it, vi } from 'vitest';
import TrashDialog from './TrashDialog';
import { ConfirmProvider } from './primitives';

const i18nMock = vi.hoisted(() => ({
  t: (key: string, values?: Record<string, string>) => key === 'sidebar.trashDeletedAt'
    ? `${key}:${values?.date ?? ''}`
    : key,
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: i18nMock.t, i18n: { language: 'fr' } }),
}));

const trashedPad = {
  id: 'test-pad-1',
  display_name: 'Pad de test isolé',
  pad_type: 'document',
  deleted_at: '2026-10-23T09:00:00Z',
};

function renderDialog(onClose = vi.fn()) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return {
    onClose,
    ...render(
      <QueryClientProvider client={queryClient}>
        <ConfirmProvider>
          <TrashDialog onClose={onClose} />
        </ConfirmProvider>
      </QueryClientProvider>,
    ),
  };
}

afterEach(() => vi.unstubAllGlobals());

describe('TrashDialog', () => {
  it('keeps the first page on failure and retries the cursor without duplicates', async () => {
    const fetch = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ pads: [trashedPad], total: 2, has_more: true, next_cursor: 'abc' }) })
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce({ ok: true, json: async () => ({ pads: [trashedPad, { ...trashedPad, id: '2', display_name: 'Suite' }], total: 2 }) });
    vi.stubGlobal('fetch', fetch);
    renderDialog();
    expect(await screen.findByText('sidebar.trashTitle (2)')).toBeInTheDocument();
    fireEvent.click(screen.getByText('dashboard.showMore'));
    fireEvent.click(await screen.findByText('sidebar.trashRetry'));
    expect(await screen.findByText('Suite')).toBeInTheDocument();
    expect(screen.getAllByText(trashedPad.display_name)).toHaveLength(1);
    expect(String(fetch.mock.calls[2]?.[0])).toContain('limit=100&cursor=abc');
  });

  it('lists an isolated trashed pad and removes it after successful restore', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ pads: [trashedPad] }) })
      .mockResolvedValueOnce({ ok: true, json: async () => ({ success: true }) });
    vi.stubGlobal('fetch', fetchMock);
    renderDialog();

    expect(await screen.findByText('Pad de test isolé')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'sidebar.trashRestore Pad de test isolé' }));

    await waitFor(() => expect(screen.queryByText('Pad de test isolé')).not.toBeInTheDocument());
    expect(fetchMock).toHaveBeenCalledWith('/api/pad/test-pad-1/restore', expect.objectContaining({ method: 'POST', credentials: 'include' }));
    expect(screen.getByText('sidebar.trashEmpty')).toBeInTheDocument();
  });

  it('shows a retry action when loading the trash fails', async () => {
    const fetchMock = vi.fn()
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce({ ok: true, json: async () => ({ pads: [trashedPad] }) });
    vi.stubGlobal('fetch', fetchMock);
    renderDialog();

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('sidebar.trashLoadError');
    fireEvent.click(alert.querySelector('button')!);
    expect(await screen.findByText('Pad de test isolé')).toBeInTheDocument();
  });

  it('keeps a pad visible and reports an error when restore fails', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ pads: [trashedPad] }) })
      .mockResolvedValueOnce({ ok: false });
    vi.stubGlobal('fetch', fetchMock);
    renderDialog();

    fireEvent.click(await screen.findByRole('button', { name: 'sidebar.trashRestore Pad de test isolé' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('sidebar.trashRestoreError');
    expect(screen.getByText('Pad de test isolé')).toBeInTheDocument();
  });

  it('keeps Tab within the dialog and returns focus to its opener on close', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({ pads: [trashedPad] }) }));
    const opener = document.createElement('button');
    document.body.appendChild(opener);
    opener.focus();
    const { unmount } = renderDialog();
    const close = screen.getByRole('button', { name: 'common.close' });
    expect(close).toHaveFocus();
    const purge = await screen.findByRole('button', { name: 'sidebar.trashPurge Pad de test isolé' });
    const dialog = screen.getByRole('dialog');
    fireEvent.keyDown(dialog, { key: 'Tab', shiftKey: true });
    expect(purge).toHaveFocus();
    fireEvent.keyDown(dialog, { key: 'Tab' });
    expect(close).toHaveFocus();
    unmount();
    expect(opener).toHaveFocus();
    opener.remove();
  });

  it('announces a restored pad and keeps focus on an available control', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ pads: [trashedPad] }) })
      .mockResolvedValueOnce({ ok: true }));
    renderDialog();
    const restore = await screen.findByRole('button', { name: 'sidebar.trashRestore Pad de test isolé' });
    restore.focus();
    fireEvent.click(restore);
    await waitFor(() => expect(screen.queryByText('Pad de test isolé')).not.toBeInTheDocument());
    expect(screen.getByRole('status')).toHaveTextContent('sidebar.trashRestored');
    expect(screen.getByRole('button', { name: 'common.close' })).toHaveFocus();
  });

  it('permanently deletes only after the named confirmation', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ pads: [trashedPad] }) })
      .mockResolvedValueOnce({ ok: true, json: async () => ({ success: true }) });
    vi.stubGlobal('fetch', fetchMock);
    renderDialog();

    fireEvent.click(await screen.findByRole('button', {
      name: 'sidebar.trashPurge Pad de test isolé',
    }));
    // Cancelling the confirmation deletes nothing.
    fireEvent.click(await screen.findByRole('button', { name: 'common.cancel' }));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Pad de test isolé')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', {
      name: 'sidebar.trashPurge Pad de test isolé',
    }));
    fireEvent.click(await screen.findByRole('button', { name: 'sidebar.trashPurge' }));
    await waitFor(() => expect(screen.queryByText('Pad de test isolé')).not.toBeInTheDocument());
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/pad/test-pad-1/permanent',
      expect.objectContaining({ method: 'DELETE', credentials: 'include' }),
    );
    expect(screen.getByRole('status')).toHaveTextContent('sidebar.trashPurged');
  });

  it('keeps a pad visible and reports an error when permanent deletion fails', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ pads: [trashedPad] }) })
      .mockResolvedValueOnce({ ok: false });
    vi.stubGlobal('fetch', fetchMock);
    renderDialog();

    fireEvent.click(await screen.findByRole('button', {
      name: 'sidebar.trashPurge Pad de test isolé',
    }));
    fireEvent.click(await screen.findByRole('button', { name: 'sidebar.trashPurge' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('sidebar.trashPurgeError');
    expect(screen.getByText('Pad de test isolé')).toBeInTheDocument();
  });

});
