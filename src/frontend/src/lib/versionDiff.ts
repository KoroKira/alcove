/**
 * Visual diffs between two pad versions (issue #72).
 *
 * Pure helpers, no rendering: HistoryPanel feeds them the `data` payloads of
 * the selected version and of the version saved just before it.
 *
 * - Document-like pads (`data.content` string, or any structured payload
 *   serialised as JSON): a line diff with added / removed / context rows.
 * - Canvas pads (`data.elements`, Excalidraw scene): an element-level
 *   summary (added / removed / modified, grouped by element type).
 */

export interface DiffRow {
  type: 'context' | 'added' | 'removed' | 'gap';
  text: string;
  /** 1-based line number in the older version, when the row exists there. */
  beforeLine?: number;
  /** 1-based line number in the newer version, when the row exists there. */
  afterLine?: number;
  /** For `gap` rows: how many unchanged lines were collapsed. */
  count?: number;
}

export interface LineDiff {
  rows: DiffRow[];
  added: number;
  removed: number;
  unchanged: number;
}

/**
 * Above this many LCS table cells the middle section is reported as a plain
 * replace (all removed, then all added) instead of an exact diff. Common
 * prefix/suffix trimming keeps real edits far below the cap; it only guards
 * against pathological full rewrites of very large documents.
 */
const MAX_LCS_CELLS = 400_000;

function splitLines(text: string): string[] {
  if (text === '') return [];
  const lines = text.split('\n');
  // A trailing newline does not create a phantom last line.
  if (lines[lines.length - 1] === '') lines.pop();
  return lines;
}

export function diffLines(before: string, after: string): LineDiff {
  const a = splitLines(before);
  const b = splitLines(after);
  const rows: DiffRow[] = [];
  let added = 0;
  let removed = 0;
  let unchanged = 0;

  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start += 1;
  let endA = a.length;
  let endB = b.length;
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) {
    endA -= 1;
    endB -= 1;
  }

  for (let i = 0; i < start; i += 1) {
    rows.push({ type: 'context', text: a[i]!, beforeLine: i + 1, afterLine: i + 1 });
    unchanged += 1;
  }

  const midA = a.slice(start, endA);
  const midB = b.slice(start, endB);
  if (midA.length * midB.length > MAX_LCS_CELLS) {
    midA.forEach((text, i) => {
      rows.push({ type: 'removed', text, beforeLine: start + i + 1 });
      removed += 1;
    });
    midB.forEach((text, i) => {
      rows.push({ type: 'added', text, afterLine: start + i + 1 });
      added += 1;
    });
  } else if (midA.length > 0 || midB.length > 0) {
    // LCS lengths table over the differing middle section only.
    const width = midB.length + 1;
    const table = new Uint32Array((midA.length + 1) * width);
    for (let i = midA.length - 1; i >= 0; i -= 1) {
      for (let j = midB.length - 1; j >= 0; j -= 1) {
        table[i * width + j] = midA[i] === midB[j]
          ? table[(i + 1) * width + j + 1]! + 1
          : Math.max(table[(i + 1) * width + j]!, table[i * width + j + 1]!);
      }
    }
    let i = 0;
    let j = 0;
    while (i < midA.length && j < midB.length) {
      if (midA[i] === midB[j]) {
        rows.push({ type: 'context', text: midA[i]!, beforeLine: start + i + 1, afterLine: start + j + 1 });
        unchanged += 1;
        i += 1;
        j += 1;
      } else if (table[(i + 1) * width + j]! >= table[i * width + j + 1]!) {
        rows.push({ type: 'removed', text: midA[i]!, beforeLine: start + i + 1 });
        removed += 1;
        i += 1;
      } else {
        rows.push({ type: 'added', text: midB[j]!, afterLine: start + j + 1 });
        added += 1;
        j += 1;
      }
    }
    while (i < midA.length) {
      rows.push({ type: 'removed', text: midA[i]!, beforeLine: start + i + 1 });
      removed += 1;
      i += 1;
    }
    while (j < midB.length) {
      rows.push({ type: 'added', text: midB[j]!, afterLine: start + j + 1 });
      added += 1;
      j += 1;
    }
  }

  for (let i = endA; i < a.length; i += 1) {
    rows.push({
      type: 'context',
      text: a[i]!,
      beforeLine: i + 1,
      afterLine: endB + (i - endA) + 1,
    });
    unchanged += 1;
  }

  return { rows, added, removed, unchanged };
}

/**
 * Collapse long unchanged runs to `context` lines around each change,
 * replacing the hidden middle with a single `gap` row. A diff with no
 * change at all collapses to one gap row.
 */
export function collapseDiffRows(rows: DiffRow[], context = 2): DiffRow[] {
  const keep = new Array<boolean>(rows.length).fill(false);
  rows.forEach((row, index) => {
    if (row.type === 'context') return;
    for (let k = Math.max(0, index - context); k <= Math.min(rows.length - 1, index + context); k += 1) {
      keep[k] = true;
    }
  });
  const out: DiffRow[] = [];
  let gap = 0;
  const flushGap = () => {
    if (gap > 0) out.push({ type: 'gap', text: '', count: gap });
    gap = 0;
  };
  rows.forEach((row, index) => {
    if (keep[index]) {
      flushGap();
      out.push(row);
    } else {
      gap += 1;
    }
  });
  flushGap();
  return out;
}

// ── Canvas element-level summary ──────────────────────────────────────────

export interface CanvasElementChange {
  id: string;
  elementType: string;
  /** Short human label: element text when present, else the type. */
  label: string;
}

export interface CanvasDiff {
  added: CanvasElementChange[];
  removed: CanvasElementChange[];
  modified: CanvasElementChange[];
  /** Added/removed/modified counts grouped by element type. */
  byType: Record<string, { added: number; removed: number; modified: number }>;
}

type JsonRecord = Record<string, unknown>;

function isRecord(value: unknown): value is JsonRecord {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function canvasElements(data: unknown): JsonRecord[] | null {
  if (!isRecord(data) || !Array.isArray(data.elements)) return null;
  return data.elements.filter(isRecord);
}

/** Fields Excalidraw bumps on every save without a user-visible change. */
const VOLATILE_ELEMENT_KEYS = new Set(['version', 'versionNonce', 'updated', 'seed']);

function stableElementJson(element: JsonRecord): string {
  const keys = Object.keys(element)
    .filter(key => !VOLATILE_ELEMENT_KEYS.has(key))
    .sort();
  return JSON.stringify(keys.map(key => [key, element[key]]));
}

function elementLabel(element: JsonRecord): string {
  const text = typeof element.text === 'string' ? element.text.trim() : '';
  if (text) return text.split('\n')[0]!.slice(0, 60);
  return typeof element.type === 'string' ? element.type : 'element';
}

function toChange(element: JsonRecord): CanvasElementChange {
  return {
    id: String(element.id ?? ''),
    elementType: typeof element.type === 'string' ? element.type : 'element',
    label: elementLabel(element),
  };
}

/**
 * Compare two canvas scenes element by element. Soft-deleted elements
 * (`isDeleted`) count as absent, so deleting an element reads as a removal
 * even though Excalidraw keeps it in the scene payload.
 */
export function diffCanvasElements(beforeData: unknown, afterData: unknown): CanvasDiff | null {
  const beforeElements = canvasElements(beforeData);
  const afterElements = canvasElements(afterData);
  if (!beforeElements || !afterElements) return null;

  const index = (elements: JsonRecord[]) => {
    const map = new Map<string, JsonRecord>();
    for (const element of elements) {
      if (element.isDeleted === true) continue;
      if (typeof element.id === 'string' && element.id) map.set(element.id, element);
    }
    return map;
  };
  const before = index(beforeElements);
  const after = index(afterElements);

  const diff: CanvasDiff = { added: [], removed: [], modified: [], byType: {} };
  const bump = (change: CanvasElementChange, kind: 'added' | 'removed' | 'modified') => {
    const entry = diff.byType[change.elementType] ?? { added: 0, removed: 0, modified: 0 };
    entry[kind] += 1;
    diff.byType[change.elementType] = entry;
  };

  for (const [id, element] of after) {
    const previous = before.get(id);
    if (!previous) {
      const change = toChange(element);
      diff.added.push(change);
      bump(change, 'added');
    } else if (stableElementJson(previous) !== stableElementJson(element)) {
      const change = toChange(element);
      diff.modified.push(change);
      bump(change, 'modified');
    }
  }
  for (const [id, element] of before) {
    if (!after.has(id)) {
      const change = toChange(element);
      diff.removed.push(change);
      bump(change, 'removed');
    }
  }
  return diff;
}

// ── Version payload classification ────────────────────────────────────────

export type VersionDiff =
  | { kind: 'canvas'; canvas: CanvasDiff }
  | { kind: 'lines'; lines: LineDiff };

/** Text used for the line diff: document content, else pretty JSON. */
export function versionText(data: unknown): string {
  if (isRecord(data) && typeof data.content === 'string') return data.content;
  if (data === null || data === undefined) return '';
  return JSON.stringify(data, null, 2) ?? '';
}

export function diffVersionData(beforeData: unknown, afterData: unknown): VersionDiff {
  const canvas = diffCanvasElements(beforeData, afterData);
  if (canvas) return { kind: 'canvas', canvas };
  return { kind: 'lines', lines: diffLines(versionText(beforeData), versionText(afterData)) };
}
