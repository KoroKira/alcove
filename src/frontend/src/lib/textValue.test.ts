import { describe, expect, it } from 'vitest';
import { compareText, textList, textValue } from './textValue';

describe('textValue', () => {
  it('passes strings through and coerces numbers', () => {
    expect(textValue('Atelier')).toBe('Atelier');
    expect(textValue(2026)).toBe('2026');
  });

  it('reads the name of legacy folder objects', () => {
    expect(textValue({ id: 'f1', name: 'Perso', parent_id: null, sort_order: 0 })).toBe('Perso');
    expect(textValue({ display_name: 'Travail' })).toBe('Travail');
  });

  it('falls back on null, booleans and nameless objects', () => {
    expect(textValue(null)).toBe('');
    expect(textValue(undefined, 'x')).toBe('x');
    expect(textValue(true)).toBe('');
    expect(textValue({ id: 'f1' })).toBe('');
  });
});

describe('compareText', () => {
  it('sorts mixed legacy values without throwing', () => {
    const values: unknown[] = [{ name: 'Zèbre' }, null, 2026, 'atelier', { id: 'x' }];
    expect(() => [...values].sort(compareText)).not.toThrow();
    expect([...values].sort(compareText).map(v => textValue(v))).toEqual([
      '', '', '2026', 'atelier', 'Zèbre',
    ]);
  });
});

describe('textList', () => {
  it('normalizes folder/tag lists and dedupes case-insensitively', () => {
    expect(textList([{ name: 'Perso' }, 'perso', null, 42, { id: 'x' }, '  Atelier ']))
      .toEqual(['Perso', '42', 'Atelier']);
    expect(textList('Perso')).toEqual([]);
    expect(textList(null)).toEqual([]);
  });
});
