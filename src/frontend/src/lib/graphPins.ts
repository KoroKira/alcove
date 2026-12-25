// Pinned graph positions (#343 tranche 2 + theme drill-down).
//
// The layout itself stays deterministic and client-side; a pin is the
// place the user gave one pad by dragging it, stored server-side per
// user and per graph scope so the same map comes back on reload and
// on another device. A theme drill-down is its own map (its layout
// spans only that theme's pads), addressed by ``?theme=tag:<label>``
// so positions chosen there never leak into the whole-library graph
// or another theme. Pins are applied over the fresh layout: a pad
// that no longer exists (or left the scope) is simply not placed,
// and a failed pins request leaves the deterministic graph untouched.

import type { GraphLayout } from './graphLayout';

export interface GraphPin {
  pad_id: string;
  x: number;
  y: number;
}

/** Pins endpoint for one map: whole library, or one theme drill-down. */
export function graphPinsPath(themeId: string | null): string {
  return themeId
    ? `/api/pad/graph/pins?theme=${encodeURIComponent(themeId)}`
    : '/api/pad/graph/pins';
}

/** Mirrors the server bound (database/models/graph_pin_model.py). */
export const GRAPH_PIN_COORD_LIMIT = 1_000_000;

export function isValidPin(pin: unknown): pin is GraphPin {
  if (!pin || typeof pin !== 'object') return false;
  const p = pin as Partial<GraphPin>;
  return typeof p.pad_id === 'string' && p.pad_id.length > 0
    && typeof p.x === 'number' && Number.isFinite(p.x)
    && Math.abs(p.x) <= GRAPH_PIN_COORD_LIMIT
    && typeof p.y === 'number' && Number.isFinite(p.y)
    && Math.abs(p.y) <= GRAPH_PIN_COORD_LIMIT;
}

/**
 * Place pinned pads at their stored coordinates and widen the layout
 * bounds so fit-view includes them. Returns the ids actually placed.
 */
export function applyGraphPins(
  layout: GraphLayout,
  pins: GraphPin[],
): Set<string> {
  const placed = new Set<string>();
  for (const pin of pins) {
    if (!isValidPin(pin)) continue;
    const node = layout.byId.get(pin.pad_id);
    if (!node) continue;
    node.x = pin.x;
    node.y = pin.y;
    placed.add(pin.pad_id);
    layout.bounds.minX = Math.min(layout.bounds.minX, pin.x);
    layout.bounds.maxX = Math.max(layout.bounds.maxX, pin.x);
    layout.bounds.minY = Math.min(layout.bounds.minY, pin.y);
    layout.bounds.maxY = Math.max(layout.bounds.maxY, pin.y);
  }
  return placed;
}
