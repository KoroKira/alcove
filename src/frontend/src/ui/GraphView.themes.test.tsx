import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

// #343 tranche 3: past the node cap the graph opens on themes
// (aggregates only), a theme click loads exactly its pads, and the
// back button returns to the themes level.

const calls: string[] = [];

vi.mock('../api/client', () => ({
  api: {
    get: vi.fn(async (url: string) => {
      calls.push(url);
      if (url.includes('/graph/pins')) return { pins: [] };
      if (url.includes('theme=tag%3Acuisine')) {
        return {
          mode: 'pads',
          theme: { id: 'tag:cuisine', kind: 'tag', label: 'cuisine', count: 2 },
          nodes: [
            { id: 'a', label: 'Tartiflette', type: 'document', tags: ['cuisine'] },
            { id: 'b', label: 'Raclette', type: 'document', tags: ['cuisine'] },
          ],
          edges: [], concepts: [], truncated: false,
        };
      }
      return {
        mode: 'themes', total: 15000, unthemed: 120,
        themes: [
          { id: 'tag:cuisine', kind: 'tag', label: 'cuisine', count: 640 },
          { id: 'term:fromage', kind: 'term', label: 'fromage', count: 512 },
        ],
        nodes: [], edges: [], concepts: [], truncated: false,
      };
    }),
    put: vi.fn(async () => ({})),
    delete: vi.fn(async () => ({})),
  },
  apiV1: { search: vi.fn(async () => []) },
}));
vi.mock('../lib/rag', () => ({ searchRag: vi.fn(async () => []) }));
vi.mock('../hooks/useWorkspaceScope', () => ({ useWorkspaceScope: () => null }));

import GraphView from './GraphView';

globalThis.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
} as unknown as typeof ResizeObserver;

describe('graph themes level', () => {
  it('opens on themes, drills into one, and comes back', async () => {
    render(<GraphView onClose={vi.fn()} onSelectPad={vi.fn()} />);

    const cuisine = await screen.findByRole('button', { name: /cuisine.*640/ });
    expect(screen.getByRole('button', { name: /fromage.*512/ })).toBeTruthy();
    expect(document.body.textContent).toContain('15000');

    fireEvent.click(cuisine);
    await waitFor(() => expect(
      calls.some(url => url.includes('theme=tag%3Acuisine')),
    ).toBe(true));
    const back = await screen.findByRole('button', { name: /backToThemes/ });
    // Drill stats name the theme and its loaded pads.
    expect(document.body.textContent).toContain('cuisine');

    fireEvent.click(back);
    await waitFor(() => expect(
      calls.some(url => url.includes('level=themes')),
    ).toBe(true));
    expect(await screen.findByRole('button', { name: /cuisine.*640/ })).toBeTruthy();
  });
});
