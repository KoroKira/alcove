import { describe, expect, it } from 'vitest';
import { orderGraphThemes, type GraphPinnedTheme } from './graphThemePins';

const themes = [
  { id: 'tag:cuisine', kind: 'tag' as const, label: 'cuisine', count: 640 },
  { id: 'term:fromage', kind: 'term' as const, label: 'fromage', count: 512 },
  { id: 'tag:voyage', kind: 'tag' as const, label: 'voyage', count: 120 },
];

describe('orderGraphThemes', () => {
  it('keeps ranked order when nothing is pinned', () => {
    expect(orderGraphThemes(themes, []).map(e => e.theme.id)).toEqual([
      'tag:cuisine', 'term:fromage', 'tag:voyage',
    ]);
  });

  it('puts pinned themes first, in pin order, without duplicates', () => {
    const pinned: GraphPinnedTheme[] = [
      { id: 'tag:voyage', kind: 'tag', label: 'voyage', count: 120, position: 1, available: true },
      { id: 'tag:cuisine', kind: 'tag', label: 'cuisine', count: 640, position: 0, available: true },
    ];
    const ordered = orderGraphThemes(themes, pinned);
    expect(ordered.map(e => e.theme.id)).toEqual([
      'tag:cuisine', 'tag:voyage', 'term:fromage',
    ]);
    expect(ordered.map(e => e.pinned)).toEqual([true, true, false]);
  });

  it('keeps a pinned theme that fell out of the ranked list, with its server count', () => {
    const pinned: GraphPinnedTheme[] = [
      { id: 'term:montagne', kind: 'term', label: 'montagne', count: 42, position: 0, available: true },
    ];
    const ordered = orderGraphThemes(themes, pinned);
    expect(ordered[0]!.theme).toMatchObject({ id: 'term:montagne', count: 42 });
    expect(ordered).toHaveLength(4);
  });

  it('keeps a faded pinned theme in place, marked unavailable', () => {
    const pinned: GraphPinnedTheme[] = [
      { id: 'tag:ancien', kind: 'tag', label: 'ancien', count: 1, position: 0, available: false },
    ];
    const ordered = orderGraphThemes(themes, pinned);
    expect(ordered[0]!).toMatchObject({
      pinned: true, available: false,
      theme: { id: 'tag:ancien', count: 1 },
    });
  });
});
