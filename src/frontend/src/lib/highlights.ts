import { apiRequest } from '../api/client';
import type { AnchorResolution, TextAnchor } from './commentAnchors';

export interface Highlight extends TextAnchor {
  id: string;
  pad_id: string;
  title: string;
  comment: string;
  mine: boolean;
}

/** Search the caller's own highlights across their pads (empty query
 *  lists them all, paginated). Shared by the Highlights panel and the
 *  multi-format quiz generator's source picker (#496). */
export async function searchHighlights(
  query: string, page = 0,
): Promise<{ items: Highlight[]; more: boolean }> {
  return apiRequest(`/api/pad/highlights/search?q=${encodeURIComponent(query)}&page=${page}`);
}

// Offsets alone cannot distinguish a replacement at the former position.
// Require one exact contextual match, including overlapping occurrences.
export function locateHighlight(source: string, anchor: TextAnchor): AnchorResolution {
  const { prefix, quote, suffix } = anchor;
  const needle = prefix + quote + suffix;
  const index = source.indexOf(needle);
  if (!quote || index < 0 || source.indexOf(needle, index + 1) >= 0
    || (!prefix && !suffix && source !== quote)) return { status: 'orphan' };
  const start = index + prefix.length;
  return { status: start === anchor.start ? 'exact' : 'moved', start, end: start + quote.length };
}

export function highlightSelection(source: string, start: number, end: number): TextAnchor | null {
  const quote = source.slice(start, end);
  if (!quote.trim() || quote.length > 2000 || start < 0 || end > source.length) return null;
  return {
    quote, start, end,
    prefix: source.slice(Math.max(0, start - 80), start).replace(/^[\uDC00-\uDFFF]/, ''),
    suffix: source.slice(end, end + 80).replace(/[\uD800-\uDBFF]$/, ''),
  };
}

export function previewHighlight(source: string, text: string) {
  const index = source.indexOf(text);
  return index < 0 || source.indexOf(text, index + 1) >= 0
    ? null : highlightSelection(source, index, index + text.length);
}

export function markdownCitation(row: Highlight) {
  return row.quote.replace(/^/gm, '> ') + '\n\n[Pad](' + window.location.origin + '/pad/' + row.pad_id + ')';
}
