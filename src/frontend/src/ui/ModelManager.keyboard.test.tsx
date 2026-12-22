import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ModelManager from './ModelManager';
import { ConfirmProvider } from './primitives';

const models = [1, 2, 3, 4].map(n => ({
  name: `modele-${n}`,
  size: n * 1e9,
  modified: '2026-12-22T00:00:00Z',
}));

function setup(list = models) {
  const onRefresh = vi.fn();
  const utils = render(
    <ConfirmProvider>
      <ModelManager installedModels={list} onModelsChanged={() => {}} onRefresh={onRefresh} />
    </ConfirmProvider>,
  );
  const rows = Array.from(utils.container.querySelectorAll<HTMLElement>('.model-mgr__installed-row'));
  return { ...utils, rows, onRefresh };
}

afterEach(() => vi.unstubAllGlobals());

describe('ModelManager keyboard navigation (#33)', () => {
  it('arrows walk the installed rows, Home/End jump to the ends, focus only', () => {
    const { container, rows } = setup();
    expect(rows).toHaveLength(4);
    expect(rows.every(row => row.tabIndex === -1)).toBe(true);

    const deleteBtn = screen.getByRole('button', { name: 'models.deleteTitle : modele-2' });
    deleteBtn.focus();
    fireEvent.keyDown(deleteBtn, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[2]);
    fireEvent.keyDown(rows[2]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[3]);
    fireEvent.keyDown(rows[3]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(rows[2]);
    fireEvent.keyDown(rows[2]!, { key: 'Home' });
    expect(document.activeElement).toBe(rows[0]);
    fireEvent.keyDown(rows[0]!, { key: 'End' });
    expect(document.activeElement).toBe(rows.at(-1));
    expect(container.querySelectorAll('.model-mgr__installed-row')).toHaveLength(4);
  });

  it('does not wrap around at either end', () => {
    const { rows } = setup();
    rows[0]!.focus();
    fireEvent.keyDown(rows[0]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(rows[0]);
    rows.at(-1)!.focus();
    fireEvent.keyDown(rows.at(-1)!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows.at(-1));
  });

  it('tabs move and activate with Left/Right/Home/End, one Tab stop', () => {
    const { container } = setup();
    const tabs = screen.getAllByRole('tab');
    expect(tabs).toHaveLength(2);
    expect(tabs[0]!.tabIndex).toBe(0);
    expect(tabs[1]!.tabIndex).toBe(-1);
    expect(tabs[0]!.getAttribute('aria-selected')).toBe('true');

    tabs[0]!.focus();
    fireEvent.keyDown(tabs[0]!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(tabs[1]);
    expect(tabs[1]!.getAttribute('aria-selected')).toBe('true');
    expect(container.querySelectorAll('.model-mgr__entry').length).toBeGreaterThan(0);

    fireEvent.keyDown(tabs[1]!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(tabs[1]);
    fireEvent.keyDown(tabs[1]!, { key: 'Home' });
    expect(document.activeElement).toBe(tabs[0]);
    expect(container.querySelectorAll('.model-mgr__installed-row')).toHaveLength(4);
    fireEvent.keyDown(tabs[0]!, { key: 'End' });
    expect(document.activeElement).toBe(tabs[1]);
  });

  it('arrows walk the catalog entries and the category chips (focus only)', () => {
    const { container } = setup();
    fireEvent.click(screen.getByRole('tab', { name: 'models.catalogTab' }));
    const entries = Array.from(container.querySelectorAll<HTMLElement>('.model-mgr__entry'));
    expect(entries.length).toBeGreaterThan(4);
    expect(entries.every(entry => entry.tabIndex === -1)).toBe(true);

    const pullBtn = entries[0]!.querySelector<HTMLButtonElement>('.model-mgr__pull-btn')!;
    pullBtn.focus();
    fireEvent.keyDown(pullBtn, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(entries[1]);
    fireEvent.keyDown(entries[1]!, { key: 'End' });
    expect(document.activeElement).toBe(entries.at(-1));
    fireEvent.keyDown(entries.at(-1)!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(entries.at(-1));
    fireEvent.keyDown(entries.at(-1)!, { key: 'Home' });
    expect(document.activeElement).toBe(entries[0]);

    const chips = Array.from(container.querySelectorAll<HTMLElement>('.model-mgr__filter'));
    chips[0]!.focus();
    fireEvent.keyDown(chips[0]!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(chips[1]);
    // Focus only: the filter itself did not change.
    expect(chips[0]!.getAttribute('aria-pressed')).toBe('true');
    fireEvent.keyDown(chips[1]!, { key: 'End' });
    expect(document.activeElement).toBe(chips.at(-1));
  });

  it('focus lands on the next row after deleting a model', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ ok: true }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    ));
    vi.stubGlobal('fetch', fetchMock);
    const { container, rows, onRefresh, rerender } = setup();
    rows[1]!.focus();
    fireEvent.click(screen.getByRole('button', { name: 'models.deleteTitle : modele-2' }));
    fireEvent.click(await screen.findByRole('button', { name: 'common.confirm' }));
    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
    // Parent refetch lands without modele-2: focus goes to the row that
    // took its place, never dropped on body.
    rerender(
      <ConfirmProvider>
        <ModelManager
          installedModels={models.filter(m => m.name !== 'modele-2')}
          onModelsChanged={() => {}}
          onRefresh={onRefresh}
        />
      </ConfirmProvider>,
    );
    const remaining = Array.from(container.querySelectorAll<HTMLElement>('.model-mgr__installed-row'));
    expect(remaining).toHaveLength(3);
    await waitFor(() => expect(document.activeElement).toBe(remaining[1]));
    expect(remaining[1]!.getAttribute('aria-label')).toContain('modele-3');
  });

  it('focus lands on the previous row after deleting the last model', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ ok: true }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    ));
    vi.stubGlobal('fetch', fetchMock);
    const { container, rows, onRefresh, rerender } = setup();
    rows.at(-1)!.focus();
    fireEvent.click(screen.getByRole('button', { name: 'models.deleteTitle : modele-4' }));
    fireEvent.click(await screen.findByRole('button', { name: 'common.confirm' }));
    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
    rerender(
      <ConfirmProvider>
        <ModelManager
          installedModels={models.filter(m => m.name !== 'modele-4')}
          onModelsChanged={() => {}}
          onRefresh={onRefresh}
        />
      </ConfirmProvider>,
    );
    const remaining = Array.from(container.querySelectorAll<HTMLElement>('.model-mgr__installed-row'));
    await waitFor(() => expect(document.activeElement).toBe(remaining.at(-1)));
    expect(remaining.at(-1)!.getAttribute('aria-label')).toContain('modele-3');
  });
});
