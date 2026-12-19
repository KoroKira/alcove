/**
 * Hover/focus prefetch of lazy pad editors (perf lot 2026-12-19).
 *
 * Opening a document or canvas pad downloads its editor chunk
 * (DocumentPad + Monaco, CanvasView + Excalidraw) on click; warming
 * the same dynamic import when the pointer or keyboard focus reaches
 * the dashboard card / sidebar row hides most of that latency behind
 * the user's own aim time. Each type loads at most once per session,
 * failures are silent (the real open path retries with
 * lazyWithRetry), and nothing is prefetched speculatively for pads
 * the user never points at — mobile data stays untouched until a
 * touch actually lands on a card.
 */

const LOADERS: Record<string, () => Promise<unknown>> = {
  document: () => import('../pad/DocumentPad'),
  latex: () => import('../pad/DocumentPad'),
  canvas: () => import('../ui/CanvasView'),
  kanban: () => import('../pad/KanbanPad'),
  gantt: () => import('../pad/GanttPad'),
  database: () => import('../pad/DatabasePad'),
};

const started = new Set<string>();

export function prefetchPadEditor(padType: string | undefined): void {
  const type = padType || 'canvas';
  const loader = LOADERS[type];
  if (!loader || started.has(type)) return;
  started.add(type);
  loader().catch(() => {
    // Let a later hover retry; the click path has its own retries.
    started.delete(type);
  });
}
