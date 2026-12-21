import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

// Issue #33 audit 2026-12-21: the graph search announced a listbox but
// the arrow keys did nothing, aria-selected was always false and Enter
// always opened the first result. It is now a combobox aligned on
// CommandPalette: focus stays in the input, arrows move the highlighted
// result (aria-activedescendant), Enter opens the highlighted pad and
// Escape closes the results only.

const nodes = ['Alpha', 'Beta', 'Gamma'].map(name => ({
  id: name.toLowerCase(), label: `Graphe clavier ${name}`, type: 'document', tags: [],
}));

vi.mock('../api/client', () => ({
  api: { get: vi.fn(async () => ({ nodes, edges: [], concepts: [] })) },
  apiV1: { search: vi.fn(async () => []) },
}));
vi.mock('../lib/rag', () => ({ searchRag: vi.fn(async () => []) }));
vi.mock('../hooks/useWorkspaceScope', () => ({ useWorkspaceScope: () => null }));

import GraphView from './GraphView';

// jsdom has no ResizeObserver; the canvas resize effect only observes.
globalThis.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
} as unknown as typeof ResizeObserver;

async function openSearch() {
  const utils = render(<GraphView onClose={vi.fn()} onSelectPad={vi.fn()} />);
  const input = utils.container.querySelector<HTMLInputElement>('.graph-search input')!;
  fireEvent.change(input, { target: { value: 'Graphe clavier' } });
  await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(3));
  return { ...utils, input };
}

describe('graph search keyboard', () => {
  it('arrows move the highlighted result, focus stays in the input', async () => {
    const { input } = await openSearch();
    input.focus();
    expect(input.getAttribute('role')).toBe('combobox');
    expect(input.getAttribute('aria-expanded')).toBe('true');
    expect(input.getAttribute('aria-activedescendant')).toBe('graph-search-option-0');
    expect(screen.getAllByRole('option').map(o => o.getAttribute('aria-selected')))
      .toEqual(['true', 'false', 'false']);

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(input.getAttribute('aria-activedescendant')).toBe('graph-search-option-1');
    expect(screen.getAllByRole('option').map(o => o.getAttribute('aria-selected')))
      .toEqual(['false', 'true', 'false']);
    expect(document.activeElement).toBe(input);

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'ArrowDown' }); // clamped, no wrap
    expect(input.getAttribute('aria-activedescendant')).toBe('graph-search-option-2');
    fireEvent.keyDown(input, { key: 'ArrowUp' });
    expect(input.getAttribute('aria-activedescendant')).toBe('graph-search-option-1');
  });

  it('Enter opens the highlighted result, not always the first', async () => {
    const { container, input } = await openSearch();
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    const highlighted = screen.getAllByRole('option')[1]!.querySelector('span')!.textContent;
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(screen.queryAllByRole('option')).toHaveLength(0));
    // The focus panel shows the highlighted pad's label.
    expect(container.textContent).toContain(highlighted);
  });

  it('Escape closes the results only, query kept', async () => {
    const { input } = await openSearch();
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(screen.queryAllByRole('option')).toHaveLength(0);
    expect(input.value).toBe('Graphe clavier');
    expect(input.getAttribute('aria-expanded')).toBe('false');
    // ArrowDown reopens on the same highlight.
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(screen.getAllByRole('option')).toHaveLength(3);
  });
});
