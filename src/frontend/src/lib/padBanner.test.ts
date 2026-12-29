import { describe, expect, it } from 'vitest';
import { coverFor, motifs, paletteNames, patternFor } from './padBanner';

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

  it('prefers custom, then content, import and finally generated art', () => {
    expect(coverFor({ kind: 'custom', url: 'custom', can_edit: false }, 'pdf', 'import')).toBe('custom');
    expect(coverFor({ kind: 'generated', can_edit: true }, 'pdf', 'import')).toBe('pdf');
    expect(coverFor(undefined, '', 'import')).toBe('import');
    expect(coverFor()).toBeUndefined();
  });
});
