import { describe, expect, it } from 'vitest';
import { fuzzyFilter, fuzzyScore } from './fuzzy';

describe('fuzzyScore accents', () => {
  it('matches regardless of diacritics, both ways', () => {
    expect(fuzzyScore('base de donnees', 'Nouvelle base de données')).not.toBeNull();
    expect(fuzzyScore('video', 'Ajouter depuis un lien (web / vidéo)')).not.toBeNull();
    expect(fuzzyScore('réunion', 'Reunion')).not.toBeNull();
    expect(fuzzyScore('xyz', 'Réunion')).toBeNull();
  });

  it('ranks an accent-folded exact word like its plain twin', () => {
    expect(fuzzyScore('cafe', 'Café')).toBe(fuzzyScore('cafe', 'Cafe'));
  });

  it('keeps items in fuzzyFilter results', () => {
    const items = ['Réunion équipe', 'Roadmap'];
    expect(fuzzyFilter(items, 'reunion', s => s).map(r => r.item)).toEqual(['Réunion équipe']);
  });
});
