import { describe, expect, it } from 'vitest';
import {
  anchorFromPreviewSelection,
  buildAnchor,
  plainQuote,
  resolveAnchor,
} from './commentAnchors';

const DOC = [
  '# Thermo',
  '',
  'En régime transitoire, le rendement chute de 12 % dès que la boucle sature.',
  '',
  'Le rendement chute aussi en régime permanent, mais plus lentement.',
].join('\n');

describe('buildAnchor', () => {
  it('captures quote, context and trimmed offsets', () => {
    const start = DOC.indexOf('  le rendement') >= 0 ? 0 : DOC.indexOf('le rendement chute de 12 %');
    const anchor = buildAnchor(DOC, start - 1, start + 'le rendement chute de 12 %'.length + 1);
    expect(anchor).not.toBeNull();
    expect(anchor?.quote).toBe('le rendement chute de 12 %');
    expect(anchor?.prefix.endsWith('transitoire, ')).toBe(true);
    expect(anchor?.suffix.startsWith(' dès que')).toBe(true);
    expect(DOC.slice(anchor?.start, anchor?.end)).toBe(anchor?.quote);
  });

  it('rejects empty, whitespace-only and oversized selections', () => {
    expect(buildAnchor(DOC, 5, 5)).toBeNull();
    const blank = DOC.indexOf('\n\n');
    expect(buildAnchor(DOC, blank, blank + 2)).toBeNull();
    const big = 'a'.repeat(3000);
    expect(buildAnchor(big, 0, 2500)).toBeNull();
  });
});

describe('resolveAnchor', () => {
  it('is exact when offsets still hold the quote', () => {
    const at = DOC.indexOf('le rendement chute de 12 %');
    const anchor = buildAnchor(DOC, at, at + 26);
    expect(anchor && resolveAnchor(DOC, anchor)).toEqual({
      status: 'exact', start: at, end: at + 26,
    });
  });

  it('follows the passage when text is inserted before it', () => {
    const at = DOC.indexOf('le rendement chute de 12 %');
    const anchor = buildAnchor(DOC, at, at + 26);
    const edited = `Préambule ajouté.\n\n${DOC}`;
    const resolved = anchor && resolveAnchor(edited, anchor);
    expect(resolved?.status).toBe('moved');
    if (resolved && resolved.status !== 'orphan') {
      expect(edited.slice(resolved.start, resolved.end)).toBe('le rendement chute de 12 %');
    }
  });

  it('uses context to pick the right occurrence of a repeated quote', () => {
    const quote = 'Le rendement chute';
    const second = DOC.lastIndexOf(quote);
    const anchor = buildAnchor(DOC, second, second + quote.length);
    const edited = `${quote} partout. ${DOC}`;
    const resolved = anchor && resolveAnchor(edited, anchor);
    expect(resolved?.status).toBe('moved');
    if (resolved && resolved.status !== 'orphan') {
      expect(edited.slice(resolved.start, resolved.end)).toBe(quote);
      expect(resolved.start).toBeGreaterThan(edited.indexOf('régime permanent') - 60);
    }
  });

  it('survives whitespace reflow of the quoted passage', () => {
    const at = DOC.indexOf('le rendement chute de 12 %');
    const anchor = buildAnchor(DOC, at, at + 26);
    const edited = DOC.replace('le rendement chute de 12 %', 'le rendement\nchute de 12 %');
    const resolved = anchor && resolveAnchor(edited, anchor);
    // Same offsets, whitespace-only change: exact is the honest answer.
    expect(resolved?.status).toBe('exact');
    if (resolved && resolved.status !== 'orphan') {
      expect(edited.slice(resolved.start, resolved.end)).toContain('chute de 12 %');
    }
  });

  it('reports orphan when the passage is gone', () => {
    const at = DOC.indexOf('le rendement chute de 12 %');
    const anchor = buildAnchor(DOC, at, at + 26);
    const edited = DOC.replace('le rendement chute de 12 % dès que la boucle sature.', 'tout va bien.');
    expect(anchor && resolveAnchor(edited, anchor)).toEqual({ status: 'orphan' });
  });
});

describe('anchorFromPreviewSelection', () => {
  it('locates plain preview text inside markdown source', () => {
    const source = 'Le **rendement** chute de `12 %` en transitoire.';
    const anchor = anchorFromPreviewSelection(source, 'rendement chute de 12 %');
    expect(anchor).not.toBeNull();
    expect(anchor?.quote).toBe('rendement chute de 12 %');
    expect(anchor && resolveAnchor(source, anchor).status).toBe('exact');
  });

  it('returns null when the text is not in the source', () => {
    expect(anchorFromPreviewSelection(DOC, 'texte absent du pad')).toBeNull();
    expect(anchorFromPreviewSelection(DOC, '   ')).toBeNull();
  });
});

describe('plainQuote', () => {
  it('strips markdown markers for display and preview matching', () => {
    expect(plainQuote('## Le **rendement** [chute](https://x.test) de `12 %`'))
      .toBe('Le rendement chute de 12 %');
  });
});
