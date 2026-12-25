import { describe, expect, it } from 'vitest';
import { buildGraphLayout, type GraphInputNode } from './graphLayout';
import { applyGraphPins, graphPinsPath, isValidPin } from './graphPins';

const node = (id: string): GraphInputNode => ({
  id, label: id, type: 'document', is_scratch: false, created_at: null, tags: [],
});

describe('graph pins', () => {
  it('places pinned pads at their stored coordinates and widens bounds', () => {
    const layout = buildGraphLayout([node('a'), node('b')], []);
    const placed = applyGraphPins(layout, [
      { pad_id: 'a', x: 4321.5, y: -987.25 },
    ]);
    expect([...placed]).toEqual(['a']);
    expect(layout.byId.get('a')).toMatchObject({ x: 4321.5, y: -987.25 });
    expect(layout.bounds.maxX).toBeGreaterThanOrEqual(4321.5);
    expect(layout.bounds.minY).toBeLessThanOrEqual(-987.25);
    // The unpinned pad keeps its deterministic layout position.
    const fresh = buildGraphLayout([node('a'), node('b')], []);
    expect(layout.byId.get('b')?.x).toBe(fresh.byId.get('b')?.x);
    expect(layout.byId.get('b')?.y).toBe(fresh.byId.get('b')?.y);
  });

  it('ignores unknown pads and invalid coordinates', () => {
    const layout = buildGraphLayout([node('a')], []);
    const before = { ...layout.byId.get('a') };
    const placed = applyGraphPins(layout, [
      { pad_id: 'gone', x: 10, y: 10 },
      { pad_id: 'a', x: Number.NaN, y: 10 },
      { pad_id: 'a', x: 10, y: Number.POSITIVE_INFINITY },
      { pad_id: 'a', x: 2_000_000, y: 10 },
    ]);
    expect(placed.size).toBe(0);
    expect(layout.byId.get('a')?.x).toBe(before.x);
    expect(layout.byId.get('a')?.y).toBe(before.y);
  });

  it('addresses whole-library and theme drill maps separately', () => {
    expect(graphPinsPath(null)).toBe('/api/pad/graph/pins');
    expect(graphPinsPath('tag:cuisine'))
      .toBe('/api/pad/graph/pins?theme=tag%3Acuisine');
    expect(graphPinsPath('term:crème brûlée'))
      .toBe('/api/pad/graph/pins?theme=term%3Acr%C3%A8me%20br%C3%BBl%C3%A9e');
  });

  it('validates pin shapes from the wire', () => {
    expect(isValidPin({ pad_id: 'a', x: 0, y: 0 })).toBe(true);
    expect(isValidPin({ pad_id: 'a', x: '0', y: 0 })).toBe(false);
    expect(isValidPin(null)).toBe(false);
    expect(isValidPin({ x: 0, y: 0 })).toBe(false);
  });
});
