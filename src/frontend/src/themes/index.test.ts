import { describe, expect, it } from 'vitest';
import { BRAND_THEME_IDS, THEMES, isBrandTheme } from './index';

describe('brand themes', () => {
  it('puts Alcove Clair and Alcove Sombre first-class', () => {
    const brand = THEMES.filter(isBrandTheme);
    expect(brand.map(t => t.id).sort()).toEqual([...BRAND_THEME_IDS].sort());
    expect(brand.map(t => t.name).sort()).toEqual(['Alcove Clair', 'Alcove Sombre']);
    expect(brand.some(t => t.dark)).toBe(true);
    expect(brand.some(t => !t.dark)).toBe(true);
  });

  it('keeps every community preset available', () => {
    expect(THEMES).toHaveLength(14);
    expect(THEMES.filter(t => !isBrandTheme(t))).toHaveLength(12);
  });
});
