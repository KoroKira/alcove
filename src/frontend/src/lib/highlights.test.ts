import { describe, expect, it } from 'vitest';
import { highlightSelection, locateHighlight, markdownCitation, previewHighlight } from './highlights';

describe('highlight anchors', () => {
  const anchor = highlightSelection('left word right', 5, 9)!;
  it('moves with unique context even when the old offset has the same quote', () => {
    expect(locateHighlight('xxxx word xxx left word right', anchor))
      .toEqual({ status: 'moved', start: 19, end: 23 });
  });
  it('rejects ambiguity, overlaps and a surviving unrelated copy', () => {
    for (const source of ['left word right left word right', 'xxxx word xxx', 'left gone right word']) {
      expect(locateHighlight(source, anchor).status).toBe('orphan');
    }
    expect(locateHighlight('aaaa', highlightSelection('aaa', 1, 2)!).status).toBe('orphan');
    expect(previewHighlight('one one', 'one')).toBeNull();
  });
  it('preserves whitespace and bounds context without slicing a surrogate pair', () => {
    const row = highlightSelection('😀' + 'x'.repeat(79) + ' a ' + 'y'.repeat(90), 81, 84)!;
    expect(row.quote).toBe(' a ');
    expect(row.prefix).toBe('x'.repeat(79));
    expect(row.suffix.length).toBe(80);
    expect(highlightSelection('x'.repeat(2001), 0, 2001)).toBeNull();
    expect(markdownCitation({ ...row, quote: 'a\nb', id: 'h', pad_id: 'p', mine: true, comment: '', title: '' }))
      .toBe(`> a\n> b\n\n[Pad](${location.origin}/pad/p)`);
  });
});
