import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, expect, it, vi } from 'vitest';
import RestoreArchive from './RestoreArchive';

function jsonResponse(payload: unknown): Response {
  return {
    ok: true,
    status: 200,
    json: async () => payload,
  } as Response;
}

function renderRestore() {
  const queryClient = new QueryClient();
  return render(
    <QueryClientProvider client={queryClient}>
      <RestoreArchive />
    </QueryClientProvider>,
  );
}

function pickArchive(container: HTMLElement) {
  const input = container.querySelector('input[type="file"]');
  expect(input).not.toBeNull();
  const file = new File(['zip-bytes'], 'alcove-export.zip', { type: 'application/zip' });
  fireEvent.change(input!, { target: { files: [file] } });
}

afterEach(() => vi.unstubAllGlobals());

describe('RestoreArchive', () => {
  it('previews first (dry-run) and only restores after explicit confirm', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({
          valid: true,
          exported_at: '2026-12-15T10:00:00+00:00',
          source_username: 'demo',
          archive_bytes: 2048,
          counts: { pads: 3, active_pads: 2, trashed_pads: 1, flashcards: 4, folders: 1 },
          folders: ['Work'],
          name_collisions: 1,
          errors: [],
          warnings: [{ code: 'sharing_not_restored', message: 'sharing dropped' }],
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          restored_pads: 3,
          restored_trashed_pads: 1,
          skipped_trashed_pads: 0,
          flashcards_created: 4,
          flashcards_skipped_duplicates: 0,
          folders_added: ['Work'],
          name_collisions: 1,
          warnings: [],
        }),
      );
    vi.stubGlobal('fetch', fetchMock);

    const { container } = renderRestore();
    pickArchive(container);

    // Preview shown, restore not applied yet.
    expect(await screen.findByText('restore.previewTitle')).toBeInTheDocument();
    expect(screen.getByText('sharing dropped')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      '/api/pad/restore/preview',
      expect.objectContaining({ method: 'POST' }),
    );

    fireEvent.click(screen.getByRole('button', { name: 'restore.confirmButton' }));

    expect(await screen.findByText('restore.doneTitle')).toBeInTheDocument();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      '/api/pad/restore',
      expect.objectContaining({ method: 'POST' }),
    );
    const applyBody = fetchMock.mock.calls[1]![1]!.body as FormData;
    expect(applyBody.get('include_trash')).toBe('true');
    expect(applyBody.get('include_flashcards')).toBe('true');
  });

  it('shows archive errors and offers no confirm button for an invalid archive', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      jsonResponse({
        valid: false,
        archive_bytes: 12,
        counts: { pads: 0, active_pads: 0, trashed_pads: 0, flashcards: 0, folders: 0 },
        folders: [],
        name_collisions: 0,
        errors: [{ code: 'not_a_zip', message: 'file is not a ZIP archive' }],
        warnings: [],
      }),
    );
    vi.stubGlobal('fetch', fetchMock);

    const { container } = renderRestore();
    pickArchive(container);

    expect(await screen.findByText('restore.invalidArchive')).toBeInTheDocument();
    expect(screen.getByText('file is not a ZIP archive')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'restore.confirmButton' })).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
