import type { ApiSearchResult } from '../api/client';
import { cleanSnippet } from './plainText';
import { textValue } from './textValue';

/**
 * Dashboard text search = title (instant, local) + full text (the same
 * scoped /api/v1/search endpoint Cmd+K uses). Before this, the dashboard
 * filtered titles only, so a word that lived in a note's body produced a
 * false "no results" while Cmd+K found it (friction audit 2026-12-17).
 */

export interface ContentHit {
  /** Cleaned one-line excerpt around the first content match. */
  excerpt: string;
  /** Number of content matches the backend reported for this pad. */
  matchCount: number;
}

/**
 * Index full-text results by pad id, keeping only pads with an actual
 * content match. A name-only hit (name_match, no matches) adds nothing:
 * the local title filter already shows that pad.
 */
export function contentHitsByPad(
  results: ApiSearchResult[],
): Map<string, ContentHit> {
  const hits = new Map<string, ContentHit>();
  for (const result of results) {
    if (!result.matches || result.matches.length === 0) continue;
    const first = result.matches[0];
    const excerpt = cleanSnippet(first?.excerpt || first?.text || '');
    hits.set(result.pad_id, {
      excerpt,
      matchCount: result.matches.length,
    });
  }
  return hits;
}

function fold(value: string) {
  return value.toLowerCase().normalize('NFD').replace(/\p{M}/gu, '');
}

/** Case-insensitive title match, same semantics as the old filter. */
export function titleMatchesQuery(title: unknown, query: string): boolean {
  const q = fold(query.trim());
  if (!q) return true;
  return fold(textValue(title)).includes(q);
}

/**
 * Does a pad belong in the dashboard text-search results? Title match
 * always counts (instant, uncapped); a content hit counts once the
 * debounced full-text answer has landed (`hits === null` while it is
 * still in flight, so we never claim an empty result prematurely —
 * the caller shows a searching state instead).
 */
export function matchesTextQuery(
  pad: { id: string; title: string },
  query: string,
  hits: ReadonlyMap<string, ContentHit> | null,
): boolean {
  if (!query.trim()) return true;
  if (titleMatchesQuery(pad.title, query)) return true;
  return hits?.has(pad.id) ?? false;
}

export interface HighlightPart {
  text: string;
  match: boolean;
}

/**
 * Split `text` around every case-insensitive occurrence of `query` so
 * the UI can wrap matches in <mark>. Plain string scanning, no regex,
 * so query characters are always literal.
 */
export function highlightParts(text: string, query: string): HighlightPart[] {
  const q = query.trim();
  if (!q || !text) return [{ text, match: false }];
  const needle = fold(q);
  if (!needle) return [{ text, match: false }];
  // Keep the original UTF-16 offsets, including decomposed accents.
  const offsets: number[] = [];
  let haystack = '';
  let offset = 0;
  for (const char of text) {
    const part = fold(char);
    for (let i = 0; i < part.length; i++) offsets.push(offset);
    haystack += part;
    offset += char.length;
  }
  offsets.push(text.length);
  const parts: HighlightPart[] = [];
  let cursor = 0;
  for (;;) {
    const at = haystack.indexOf(needle, cursor);
    if (at === -1) break;
    if (at > cursor) parts.push({ text: text.slice(offsets[cursor], offsets[at]), match: false });
    parts.push({ text: text.slice(offsets[at], offsets[at + needle.length]), match: true });
    cursor = at + needle.length;
  }
  if (cursor < haystack.length) parts.push({ text: text.slice(offsets[cursor]), match: false });
  return parts.length > 0 ? parts : [{ text, match: false }];
}
