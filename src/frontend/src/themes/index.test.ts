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

describe("brand violet DA", () => {
  const lum = (hex: string) => {
    const c = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
      .map(v => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
    return 0.2126 * c[0]! + 0.7152 * c[1]! + 0.0722 * c[2]!;
  };
  const ratio = (a: string, b: string) => {
    const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
    return (hi! + 0.05) / (lo! + 0.05);
  };

  it("uses the original violet logo accent with AA on-accent contrast", () => {
    const brand = THEMES.filter(isBrandTheme);
    for (const t of brand) {
      expect(t.vars["--ap-accent"]).toMatch(/^#(534ab7|8b82e8)$/);
      expect(ratio(t.vars["--ap-accent"]!, t.vars["--ap-on-accent"]!)).toBeGreaterThanOrEqual(4.5);
      expect(ratio(t.vars["--ap-accent"]!, t.vars["--ap-bg0"]!)).toBeGreaterThanOrEqual(3);
    }
  });
});
