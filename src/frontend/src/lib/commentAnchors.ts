/**
 * Text-selection comment anchors (issue #73, selection lot).
 *
 * A thread anchored to a passage of a document pad stores the exact
 * selected text (quote), the surrounding context (prefix/suffix) and
 * the character offsets in the pad source at creation time. After
 * edits the anchor is re-located in this order:
 *
 *   1. the stored offsets still hold the quote  -> "exact"
 *   2. prefix + quote + suffix (then either side) -> "moved"
 *   3. the quote occurrence nearest the old offsets -> "moved"
 *   4. a whitespace-normalised quote match        -> "moved"
 *   5. nothing matches                            -> "orphan"
 *
 * Orphaned anchors are reported as such: the thread keeps its quote
 * snapshot in the panel, but no highlight is faked onto other text.
 */

export interface TextAnchor {
  quote: string;
  prefix: string;
  suffix: string;
  start: number;
  end: number;
}

export type AnchorResolution =
  | { status: 'exact' | 'moved'; start: number; end: number }
  | { status: 'orphan' };

export const MAX_ANCHOR_QUOTE_CHARS = 2000;
export const ANCHOR_CONTEXT_CHARS = 80;

/** Build an anchor from source offsets (Monaco selection). Returns
 * null for empty/whitespace-only or oversized selections. */
export function buildAnchor(
  content: string,
  start: number,
  end: number,
): TextAnchor | null {
  if (start < 0 || end <= start || end > content.length) return null;
  const raw = content.slice(start, end);
  const quote = raw.trim();
  if (!quote || quote.length > MAX_ANCHOR_QUOTE_CHARS) return null;
  const lead = raw.length - raw.trimStart().length;
  const trimmedStart = start + lead;
  const trimmedEnd = trimmedStart + quote.length;
  return {
    quote,
    prefix: content.slice(Math.max(0, trimmedStart - ANCHOR_CONTEXT_CHARS), trimmedStart),
    suffix: content.slice(trimmedEnd, trimmedEnd + ANCHOR_CONTEXT_CHARS),
    start: trimmedStart,
    end: trimmedEnd,
  };
}

/** Strip the markdown markers a rendered preview would not show, so a
 * source quote can be found in rendered text (and displayed cleanly). */
export function plainQuote(quote: string): string {
  return quote
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/^\s{0,3}#{1,6}\s+/gm, '')
    .replace(/^\s{0,3}>\s?/gm, '')
    .replace(/^\s*(?:[-*+]|\d+[.)])\s+/gm, '')
    .replace(/(\*\*|__)(.*?)\1/g, '$2')
    .replace(/(\*|_)(.*?)\1/g, '$2')
    .replace(/~~(.*?)~~/g, '$1')
    .replace(/`([^`]*)`/g, '$1')
    .replace(/\s+/g, ' ')
    .trim();
}

interface SearchIndex {
  text: string;
  /** map[i] = source offset of text[i]; map[text.length] = end offset. */
  map: number[];
}

/** Whitespace-collapsed view of `content` with a back-map to source
 * offsets. With `stripMarkdown`, inline markers are dropped too, so
 * rendered (plain) text can be located in the markdown source. */
function searchIndex(content: string, stripMarkdown: boolean): SearchIndex {
  let text = '';
  const map: number[] = [];
  let pendingSpaceFrom = -1;
  for (let i = 0; i < content.length; i += 1) {
    const ch = content[i] as string;
    if (stripMarkdown && '*_`~'.includes(ch)) continue;
    if (/\s/.test(ch)) {
      if (text.length > 0 && pendingSpaceFrom < 0) pendingSpaceFrom = i;
      continue;
    }
    if (pendingSpaceFrom >= 0) {
      text += ' ';
      map.push(pendingSpaceFrom);
      pendingSpaceFrom = -1;
    }
    text += ch;
    map.push(i);
  }
  map.push(content.length);
  return { text, map };
}

function occurrences(haystack: string, needle: string): number[] {
  const found: number[] = [];
  if (!needle) return found;
  let at = haystack.indexOf(needle);
  while (at >= 0) {
    found.push(at);
    at = haystack.indexOf(needle, at + 1);
  }
  return found;
}

function nearest(candidates: number[], target: number): number | null {
  let best: number | null = null;
  for (const candidate of candidates) {
    if (best === null || Math.abs(candidate - target) < Math.abs(best - target)) {
      best = candidate;
    }
  }
  return best;
}

/** Re-locate an anchor in the current pad source. */
export function resolveAnchor(content: string, anchor: TextAnchor): AnchorResolution {
  const { quote, prefix, suffix, start, end } = anchor;
  if (!quote) return { status: 'orphan' };

  // 1. Stored offsets still hold the quote (raw, or plain-equal when
  //    the selection came from the rendered preview and the span
  //    includes markdown markers).
  if (start >= 0 && end > start && end <= content.length) {
    const slice = content.slice(start, end);
    if (slice === quote || plainQuote(slice) === plainQuote(quote)) {
      return { status: 'exact', start, end };
    }
  }

  // 2. Full context, then either side of it.
  const contextNeedles = [
    prefix && suffix ? prefix + quote + suffix : '',
    prefix ? prefix + quote : '',
    suffix ? quote + suffix : '',
  ].filter(Boolean);
  for (const needle of contextNeedles) {
    const at = nearest(occurrences(content, needle), start);
    if (at !== null) {
      const quoteAt = at + (needle.startsWith(prefix) && prefix ? prefix.length : 0);
      return { status: 'moved', start: quoteAt, end: quoteAt + quote.length };
    }
  }

  // 3. Bare quote, nearest occurrence to the original offsets.
  const bare = nearest(occurrences(content, quote), start);
  if (bare !== null) return { status: 'moved', start: bare, end: bare + quote.length };

  // 4. Whitespace-normalised quote (reflowed paragraphs, preview text).
  const index = searchIndex(content, true);
  const needle = plainQuote(quote);
  const hits = occurrences(index.text, needle)
    .map(at => ({ at, sourceAt: index.map[at] ?? 0 }));
  if (hits.length > 0) {
    const target = Math.min(start, content.length);
    const best = hits.reduce((a, b) =>
      Math.abs(b.sourceAt - target) < Math.abs(a.sourceAt - target) ? b : a);
    const sourceStart = best.sourceAt;
    const sourceEnd = index.map[best.at + needle.length] ?? content.length;
    return { status: 'moved', start: sourceStart, end: Math.max(sourceEnd, sourceStart + 1) };
  }

  return { status: 'orphan' };
}

/** Build an anchor from text selected in the rendered preview: locate
 * the plain text in the markdown source (exact first, then the
 * marker-stripped whitespace-normalised index). Null when the passage
 * cannot be found in the source at all. */
export function anchorFromPreviewSelection(
  content: string,
  selectedText: string,
): TextAnchor | null {
  const selected = selectedText.replace(/\s+/g, ' ').trim();
  if (!selected || selected.length > MAX_ANCHOR_QUOTE_CHARS) return null;

  const exactAt = content.indexOf(selected);
  if (exactAt >= 0) return buildAnchor(content, exactAt, exactAt + selected.length);

  const index = searchIndex(content, true);
  const at = index.text.indexOf(selected);
  if (at < 0) return null;
  const start = index.map[at] ?? 0;
  const end = index.map[at + selected.length] ?? content.length;
  const anchor = buildAnchor(content, start, end);
  if (!anchor) return null;
  // Keep the plain quote the user actually selected; the offsets span
  // the source (markers included) and resolveAnchor accepts the pair.
  return { ...anchor, quote: selected };
}
