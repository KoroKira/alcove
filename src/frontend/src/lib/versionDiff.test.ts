import { describe, expect, it } from 'vitest';
import {
  collapseDiffRows,
  diffCanvasElements,
  diffLines,
  diffVersionData,
  versionText,
} from './versionDiff';

describe('diffLines', () => {
  it('marks added, removed and unchanged lines with line numbers', () => {
    const diff = diffLines('alpha\nbeta\ngamma', 'alpha\nBETA\ngamma\ndelta');
    expect(diff.added).toBe(2);
    expect(diff.removed).toBe(1);
    expect(diff.unchanged).toBe(2);
    expect(diff.rows).toEqual([
      { type: 'context', text: 'alpha', beforeLine: 1, afterLine: 1 },
      { type: 'removed', text: 'beta', beforeLine: 2 },
      { type: 'added', text: 'BETA', afterLine: 2 },
      { type: 'context', text: 'gamma', beforeLine: 3, afterLine: 3 },
      { type: 'added', text: 'delta', afterLine: 4 },
    ]);
  });

  it('reports identical texts as fully unchanged', () => {
    const diff = diffLines('same\nlines\n', 'same\nlines');
    expect(diff).toMatchObject({ added: 0, removed: 0, unchanged: 2 });
  });

  it('diffs against an empty version as pure additions', () => {
    const diff = diffLines('', 'one\ntwo');
    expect(diff).toMatchObject({ added: 2, removed: 0, unchanged: 0 });
  });

  it('keeps moved blocks readable instead of flagging every line', () => {
    const before = ['a', 'b', 'c', 'd', 'e'].join('\n');
    const after = ['a', 'c', 'd', 'e', 'b'].join('\n');
    const diff = diffLines(before, after);
    expect(diff.added).toBe(1);
    expect(diff.removed).toBe(1);
    expect(diff.unchanged).toBe(4);
  });
});

describe('collapseDiffRows', () => {
  it('keeps two context lines around a change and gaps the rest', () => {
    const before = Array.from({ length: 12 }, (_, i) => `line ${i + 1}`).join('\n');
    const after = before.replace('line 6', 'line six');
    const rows = collapseDiffRows(diffLines(before, after).rows);
    expect(rows.map(r => r.type)).toEqual([
      'gap', 'context', 'context', 'removed', 'added', 'context', 'context', 'gap',
    ]);
    expect(rows[0]).toMatchObject({ type: 'gap', count: 3 });
    expect(rows[rows.length - 1]).toMatchObject({ type: 'gap', count: 4 });
  });

  it('collapses a change-free diff to a single gap', () => {
    const rows = collapseDiffRows(diffLines('a\nb\nc', 'a\nb\nc').rows);
    expect(rows).toEqual([{ type: 'gap', text: '', count: 3 }]);
  });
});

describe('diffCanvasElements', () => {
  const rect = { id: 'r1', type: 'rectangle', x: 0, y: 0, version: 1, versionNonce: 10 };
  const label = { id: 't1', type: 'text', text: 'Bonjour\nle monde', x: 5, version: 1, versionNonce: 11 };

  it('summarises added, removed and modified elements by type', () => {
    const before = { elements: [rect, label, { id: 'e1', type: 'ellipse', x: 1 }] };
    const after = {
      elements: [
        { ...rect, x: 40, version: 2, versionNonce: 99 },
        { ...label, version: 3, versionNonce: 42 },
        { id: 'a1', type: 'arrow', x: 2 },
      ],
    };
    const diff = diffCanvasElements(before, after)!;
    expect(diff.added).toEqual([{ id: 'a1', elementType: 'arrow', label: 'arrow' }]);
    expect(diff.removed).toEqual([{ id: 'e1', elementType: 'ellipse', label: 'ellipse' }]);
    expect(diff.modified).toEqual([{ id: 'r1', elementType: 'rectangle', label: 'rectangle' }]);
    expect(diff.byType).toEqual({
      rectangle: { added: 0, removed: 0, modified: 1 },
      arrow: { added: 1, removed: 0, modified: 0 },
      ellipse: { added: 0, removed: 1, modified: 0 },
    });
  });

  it('ignores volatile Excalidraw fields and counts soft-deletes as removals', () => {
    const before = { elements: [rect, label] };
    const after = {
      elements: [
        { ...rect, version: 9, versionNonce: 123, updated: 456 },
        { ...label, isDeleted: true },
      ],
    };
    const diff = diffCanvasElements(before, after)!;
    expect(diff.added).toHaveLength(0);
    expect(diff.modified).toHaveLength(0);
    expect(diff.removed).toEqual([{ id: 't1', elementType: 'text', label: 'Bonjour' }]);
  });

  it('returns null when either payload is not a canvas scene', () => {
    expect(diffCanvasElements({ content: 'doc' }, { elements: [] })).toBeNull();
    expect(diffCanvasElements(null, { elements: [] })).toBeNull();
  });
});

describe('diffVersionData', () => {
  it('uses a line diff for document content', () => {
    const diff = diffVersionData({ content: 'a\nb' }, { content: 'a\nc' });
    expect(diff.kind).toBe('lines');
    if (diff.kind === 'lines') expect(diff.lines).toMatchObject({ added: 1, removed: 1 });
  });

  it('uses the canvas summary for scenes and JSON lines for structured pads', () => {
    expect(diffVersionData({ elements: [] }, { elements: [{ id: 'x', type: 'text', text: 'hi' }] }).kind)
      .toBe('canvas');
    const kanban = diffVersionData(
      { columns: [{ id: 'c1', title: 'Todo', cards: [] }] },
      { columns: [{ id: 'c1', title: 'Doing', cards: [] }] },
    );
    expect(kanban.kind).toBe('lines');
    if (kanban.kind === 'lines') {
      expect(kanban.lines.added).toBe(1);
      expect(kanban.lines.removed).toBe(1);
    }
  });

  it('extracts document text and falls back to pretty JSON', () => {
    expect(versionText({ content: 'hello', format: 'markdown' })).toBe('hello');
    expect(versionText({ columns: [] })).toContain('"columns"');
    expect(versionText(null)).toBe('');
  });
});
