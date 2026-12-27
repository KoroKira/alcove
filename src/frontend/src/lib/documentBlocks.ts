/**
 * Container-aware extraction of the document preview's block widgets
 * (widgets lot 2026-12-26, reserve of #444).
 *
 * renderContent swaps mermaid fences, flashcard decks (Q:/A: lines)
 * and habit items (`- [ ] name :: habit`) for placeholder tokens before
 * marked runs; restorePlaceholders puts the widget back only where
 * marked rendered the token as a paragraph of its own (`<p>TOKEN</p>`,
 * or `<li>TOKEN</li>` for a fence opened on a list marker line).
 *
 * The old regexes only matched at column 0, so inside a blockquote or a
 * list item a widget either stayed raw text (habit, deck) or left its
 * container and kept the `> ` prefixes in its source (mermaid). Here
 * each line is read with its container prefix (quote markers and
 * indentation): the widget body is taken without the prefix and the
 * token is written back with the same prefix, fenced by prefixed blank
 * lines, so marked renders `<p>TOKEN</p>` inside the same blockquote or
 * list item.
 *
 * Fenced code blocks other than mermaid are masked while the widgets
 * are read (their habit/Q:/A: lines are code, not widgets), as is
 * inline code for math (`$HOME` in a command is not TeX). Masks are
 * single-line tokens restored to the exact source before marked runs.
 */

export interface FlashPair { q: string; a: string }
export interface HabitItem { name: string; done: boolean }
export interface BlockWidgets {
  text: string;
  mermaid: string[];
  decks: FlashPair[][];
  habits: HabitItem[];
}

export const mermaidToken = (id: number) => `MERMAID_PLACEHOLDER_${id}`;
export const deckToken = (id: number) => `FLASHDECK_${id}_END`;
export const habitToken = (id: number) => `HABIT_ITEM_${id}_END`;

// Quote markers and indentation in front of a block: '', '> ', '  ', '>   '…
const PREFIX = String.raw`((?:[ \t]*>)*[ \t]*)`;
const FENCE_OPEN_RE = new RegExp(String.raw`^${PREFIX}((?:[-*+]|\d{1,9}[.)])[ \t]+)?(\`{3,}|~{3,})(.*)$`);
const FENCE_CLOSE_RE = /^[ \t]*(`{3,}|~{3,})[ \t]*$/;
const HABIT_RE = new RegExp(String.raw`^${PREFIX}- \[([ x])\] (.+?) :: habit[ \t]*$`);
const QUESTION_RE = new RegExp(String.raw`^${PREFIX}Q:[ \t]*(.+)$`);
const ANSWER_RE = /^A:[ \t]*(.+)$/;
const LIST_ITEM_RE = /^[ \t]*(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$)/;

const MASK = '\u0000';
const CODE_MASK_RE = /\u0000C(\d+)\u0000/g;
const INLINE_MASK_RE = /\u0000I(\d+)\u0000/g;
const INLINE_CODE_RE = /(`+)[^`\n](?:[^\n]*?[^`\n])?\1(?!`)/g;

function columns(ws: string): number {
  let col = 0;
  for (const ch of ws) col = ch === '\t' ? col + 4 - (col % 4) : col + 1;
  return col;
}

function quoteDepth(prefix: string): number {
  return (prefix.match(/>/g) ?? []).length;
}

/** Indentation width inside the innermost quote of a prefix. */
function innerWidth(prefix: string): number {
  const last = prefix.lastIndexOf('>');
  if (last < 0) return columns(prefix);
  return columns(prefix.slice(last + 1).replace(/^[ \t]/, ''));
}

/** Drops `depth` quote markers then up to `width` columns of
 *  indentation; null when the line has left the quote. */
function stripContainer(line: string, depth: number, width: number): string | null {
  let rest = line;
  for (let d = 0; d < depth; d++) {
    const m = /^[ \t]{0,3}>[ \t]?/.exec(rest);
    if (!m) return null;
    rest = rest.slice(m[0].length);
  }
  let col = 0;
  let k = 0;
  while (k < rest.length && col < width && (rest[k] === ' ' || rest[k] === '\t')) {
    col = rest[k] === '\t' ? col + 4 - (col % 4) : col + 1;
    k++;
  }
  return rest.slice(k);
}

/** Four columns of indentation are an indented code block unless they
 *  continue a list item: only then may a widget start there. */
function containerAllows(lines: string[], i: number, prefix: string): boolean {
  const width = innerWidth(prefix);
  if (width < 4) return true;
  const depth = quoteDepth(prefix);
  for (let k = i - 1; k >= 0; k--) {
    const s = stripContainer(lines[k] ?? '', depth, 0);
    if (s === null) return false;
    if (!s.trim()) continue;
    if (columns(/^[ \t]*/.exec(s)?.[0] ?? '') >= width) continue;
    return LIST_ITEM_RE.test(s);
  }
  return false;
}

/** The token on a line of its own, fenced by blank lines that keep the
 *  container's quote markers (`>`), so it stays in the same block. */
function framed(prefix: string, token: string): string[] {
  const blank = prefix.trimEnd();
  return [blank, prefix + token, blank];
}

interface Fence { end: number; closed: boolean; info: string; prefix: string; marker: string }

/** Fence opened at line i, or null. `end` is the index after the fence. */
function readFence(lines: string[], i: number): Fence | null {
  const m = FENCE_OPEN_RE.exec(lines[i] ?? '');
  if (!m) return null;
  const [, prefix = '', marker = '', fence = '', info = ''] = m;
  if (fence[0] === '`' && info.includes('`')) return null; // inline code, not a fence
  if (!containerAllows(lines, i, prefix)) return null;
  const depth = quoteDepth(prefix);
  for (let j = i + 1; j < lines.length; j++) {
    const s = stripContainer(lines[j] ?? '', depth, 0);
    if (s === null) return { end: j, closed: false, info, prefix, marker };
    const c = FENCE_CLOSE_RE.exec(s);
    if (c && c[1]![0] === fence[0] && c[1]!.length >= fence.length) {
      return { end: j + 1, closed: true, info, prefix, marker };
    }
  }
  return { end: lines.length, closed: false, info, prefix, marker };
}

/** Masks every fenced code block (and, with `widgets`, extracts the
 *  mermaid fences, decks and habits around them). */
function scan(text: string, widgets: boolean): BlockWidgets & { code: string[] } {
  const lines = text.split('\n');
  const out: string[] = [];
  const code: string[] = [];
  const result = { mermaid: [] as string[], decks: [] as FlashPair[][], habits: [] as HabitItem[] };
  let i = 0;
  while (i < lines.length) {
    const line = lines[i] ?? '';
    const fence = readFence(lines, i);
    if (fence) {
      const depth = quoteDepth(fence.prefix);
      const width = innerWidth(fence.prefix) + columns(fence.marker);
      if (widgets && fence.closed && /^mermaid\b/i.test(fence.info.trim())) {
        const body = lines.slice(i + 1, fence.end - 1)
          .map(l => stripContainer(l, depth, width) ?? '');
        const id = result.mermaid.length;
        result.mermaid.push(body.join('\n').trim());
        if (fence.marker) out.push(fence.prefix + fence.marker + mermaidToken(id));
        else out.push(...framed(fence.prefix, mermaidToken(id)));
      } else {
        const lead = fence.prefix + fence.marker;
        code.push([line.slice(lead.length), ...lines.slice(i + 1, fence.end)].join('\n'));
        out.push(`${lead}${MASK}C${code.length - 1}${MASK}`);
      }
      i = fence.end;
      continue;
    }
    if (widgets) {
      const habit = HABIT_RE.exec(line);
      if (habit && containerAllows(lines, i, habit[1] ?? '')) {
        const id = result.habits.length;
        result.habits.push({ name: (habit[3] ?? '').trim(), done: habit[2] === 'x' });
        out.push(...framed(habit[1] ?? '', habitToken(id)));
        i++;
        continue;
      }
      const question = QUESTION_RE.exec(line);
      if (question && containerAllows(lines, i, question[1] ?? '')) {
        const prefix = question[1] ?? '';
        const pairs: FlashPair[] = [];
        let j = i;
        const blankInContainer = (l: string | undefined) => l !== undefined && l.trim() === prefix.trim();
        while (j + 1 < lines.length) {
          // Pairs separated by blank lines (same container) are one deck,
          // as the guide, the link import and the AI write them: only a
          // non-Q/A line (text, heading…) ends the deck.
          if (pairs.length > 0 && blankInContainer(lines[j])) {
            let k = j;
            while (blankInContainer(lines[k])) k++;
            const next = QUESTION_RE.exec(lines[k] ?? '');
            const nextAnswer = (lines[k + 1] ?? '').startsWith(prefix) ? (lines[k + 1] ?? '').slice(prefix.length) : '';
            if (!next || next[1] !== prefix || !ANSWER_RE.test(nextAnswer)) break;
            j = k;
          }
          const q = QUESTION_RE.exec(lines[j] ?? '');
          if (!q || q[1] !== prefix) break;
          const a = ANSWER_RE.exec((lines[j + 1] ?? '').startsWith(prefix) ? (lines[j + 1] ?? '').slice(prefix.length) : '');
          if (!a) break;
          pairs.push({ q: (q[2] ?? '').trim(), a: (a[1] ?? '').trim() });
          j += 2;
        }
        if (pairs.length > 0) {
          const id = result.decks.length;
          result.decks.push(pairs);
          out.push(...framed(prefix, deckToken(id)));
          i = j;
          continue;
        }
      }
    }
    out.push(line);
    i++;
  }
  return { text: out.join('\n'), code, ...result };
}

export function extractBlockWidgets(text: string): BlockWidgets & { restoreCode: (s: string) => string } {
  const { code, ...widgets } = scan(text, true);
  return {
    ...widgets,
    restoreCode: (s: string) => s.replace(CODE_MASK_RE, (m, k: string) => code[Number(k)] ?? m),
  };
}

/** Fenced and inline code masked, for the math pass. */
export function maskCode(text: string): { text: string; restore: (s: string) => string } {
  const { text: fenced, code } = scan(text, false);
  const inline: string[] = [];
  const masked = fenced.replace(INLINE_CODE_RE, (span) => {
    inline.push(span);
    return `${MASK}I${inline.length - 1}${MASK}`;
  });
  return {
    text: masked,
    restore: (s: string) => s
      .replace(INLINE_MASK_RE, (m, k: string) => inline[Number(k)] ?? m)
      .replace(CODE_MASK_RE, (m, k: string) => code[Number(k)] ?? m),
  };
}
