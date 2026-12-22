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

const trashedPads = [1, 2, 3].map(n => ({
  id: `test-pad-${n}`,
  display_name: `Pad corbeille ${n}`,
  pad_type: 'document',
  deleted_at: '2026-10-23T09:00:00Z',
}));

async function openDialog(onClose = vi.fn()) {
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => ({
    ok: true,
    json: async () => (init?.method && init.method !== 'GET' ? { success: true } : { pads: trashedPads }),
  }));
  vi.stubGlobal('fetch', fetchMock);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { container } = render(
    <QueryClientProvider client={queryClient}>
      <ConfirmProvider>
        <TrashDialog onClose={onClose} />
      </ConfirmProvider>
    </QueryClientProvider>,
  );
  await screen.findByText('Pad corbeille 1');
  const rows = Array.from(container.querySelectorAll<HTMLElement>('.trash-dialog__item'));
  expect(rows).toHaveLength(3);
  return { container, rows, fetchMock, onClose };
}

afterEach(() => vi.unstubAllGlobals());

describe('TrashDialog keyboard navigation (#33)', () => {
  it('arrows walk the rows, Home/End jump to the ends, focus only', async () => {
    const { rows, fetchMock } = await openDialog();

    // No extra Tab stop: rows are arrow-reachable only.
    expect(rows.every(row => row.tabIndex === -1)).toBe(true);

    // Entry point a keyboard user already has: a row action button.
    const restoreBtn = rows[0]!.querySelector('button')!;
    restoreBtn.focus();
    fireEvent.keyDown(restoreBtn, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[1]);
    fireEvent.keyDown(rows[1]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[2]);
    fireEvent.keyDown(rows[2]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(rows[1]);
    fireEvent.keyDown(rows[1]!, { key: 'Home' });
    expect(document.activeElement).toBe(rows[0]);
    fireEvent.keyDown(rows[0]!, { key: 'End' });
    expect(document.activeElement).toBe(rows.at(-1));

    // Navigation never restores or purges anything.
    const mutations = fetchMock.mock.calls.filter(([, init]) => {
      const method = (init as RequestInit | undefined)?.method;
      return method && method !== 'GET';
    });
    expect(mutations).toHaveLength(0);
  });

  it('does not wrap around at either end', async () => {
    const { rows } = await openDialog();

    rows[0]!.focus();
    fireEvent.keyDown(rows[0]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(rows[0]);
    rows.at(-1)!.focus();
    fireEvent.keyDown(rows.at(-1)!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows.at(-1));
  });

  it('focus lands on the next row after restoring the focused row', async () => {
    const { container, rows } = await openDialog();

    rows[1]!.focus();
    fireEvent.click(screen.getByRole('button', { name: 'sidebar.trashRestore Pad corbeille 2' }));
    await waitFor(() => expect(screen.queryByText('Pad corbeille 2')).not.toBeInTheDocument());

    const remaining = Array.from(container.querySelectorAll<HTMLElement>('.trash-dialog__item'));
    expect(remaining).toHaveLength(2);
    // The row that took the restored row's place (formerly row 3).
    expect(document.activeElement).toBe(remaining[1]);
    expect(remaining[1]).toHaveTextContent('Pad corbeille 3');
  });

  it('focus lands on the previous row after purging the last row', async () => {
    const { container, rows } = await openDialog();

    rows[2]!.focus();
    fireEvent.click(screen.getByRole('button', { name: 'sidebar.trashPurge Pad corbeille 3' }));
    fireEvent.click(await screen.findByRole('button', { name: 'sidebar.trashPurge' }));
    await waitFor(() => expect(screen.queryByText('Pad corbeille 3')).not.toBeInTheDocument());

    const remaining = Array.from(container.querySelectorAll<HTMLElement>('.trash-dialog__item'));
    expect(remaining).toHaveLength(2);
    expect(document.activeElement).toBe(remaining[1]);
    expect(remaining[1]).toHaveTextContent('Pad corbeille 2');
  });

  it('Escape still closes the dialog', async () => {
    const onClose = vi.fn();
    const { rows } = await openDialog(onClose);

    rows[0]!.focus();
    fireEvent.keyDown(rows[0]!, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
