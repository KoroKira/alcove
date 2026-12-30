import { describe, expect, it } from 'vitest';
import { coverFor, getCardFallback, motifs, paletteNames, patternFor, setCardFallback } from './padBanner';

describe('pad banner', () => {
  it('is stable, varies with title and salt and has bounded geometry', () => {
    const pattern = patternFor('id', 'Name');
    expect(patternFor('id', 'Name')).toEqual(pattern);
    expect(patternFor('id', 'Rename')).not.toEqual(pattern);
    expect(patternFor('id', 'Name', { seed_salt: 1 })).not.toEqual(pattern);
    const signatures = new Set<string>();
    for (let i = 0; i < 200; i++) {
      const result = patternFor(String(i), 'Name');
      expect(motifs).toContain(result.motif);
      expect(paletteNames).toContain(result.palette);
      expect(result.paths.length).toBeLessThanOrEqual(32);
      signatures.add(JSON.stringify(result.paths));
    }
    expect(signatures.size).toBeGreaterThan(195);
  });

  it.each(motifs)('varies %s geometry independently of color, stroke width and rotation', motif => {
    const signatures = new Set<string>();
    for (let i = 0; i < 200; i++) {
      const { paths } = patternFor(String(i), 'Name', { motif, palette: 'violet' });
      signatures.add(paths.map(path => path.d).join('|'));
    }
    expect(signatures.size).toBeGreaterThan(195);
  });

  it.each(motifs)('respects %s and every palette', motif => {
    for (const palette of paletteNames) {
      expect(patternFor('id', '', { motif, palette })).toMatchObject({ motif, palette });
    }
  });

  it('prefers custom, explicit generated, content, import, then auto art', () => {
    expect(coverFor({ kind: 'custom', url: 'custom', can_edit: false }, 'pdf', 'import')).toBe('custom');
    // Explicit generated choice beats content/PDF and imported images.
    expect(coverFor({ kind: 'generated', motif: 'arcs', palette: 'prune', can_edit: true }, 'pdf', 'import')).toBeUndefined();
    expect(coverFor({ kind: 'generated', seed_salt: 7, can_edit: true }, 'pdf', 'import')).toBeUndefined();
    expect(coverFor({ kind: 'auto', can_edit: true }, 'pdf', 'import')).toBe('pdf');
    expect(coverFor(undefined, 'pdf', 'import')).toBe('pdf');
    expect(coverFor(undefined, '', 'import')).toBe('import');
    expect(coverFor()).toBeUndefined();
  });

  it('defaults the no-image fallback to the generated banner and keeps an explicit text choice', () => {
    // No stored choice (new user / never chose): generated, per
    // Guilhem's 2026-12-30 verdict. An explicitly stored choice —
    // text included — is never overwritten by the new default.
    localStorage.removeItem('alcove-card-fallback');
    expect(getCardFallback()).toBe('generated');
    localStorage.setItem('alcove-card-fallback', 'text');
    expect(getCardFallback()).toBe('text');
    localStorage.setItem('alcove-card-fallback', 'generated');
    expect(getCardFallback()).toBe('generated');
    setCardFallback('text');
    expect(getCardFallback()).toBe('text');
    expect(localStorage.getItem('alcove-card-fallback')).toBe('text');
    setCardFallback('generated');
    expect(getCardFallback()).toBe('generated');
    expect(localStorage.getItem('alcove-card-fallback')).toBe('generated');
    localStorage.removeItem('alcove-card-fallback');
  });
});
