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

function luminance(hex: string): number {
  const channels = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map(c => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * (channels[0] ?? 0) + 0.7152 * (channels[1] ?? 0) + 0.0722 * (channels[2] ?? 0);
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return ((hi ?? 0) + 0.05) / ((lo ?? 0) + 0.05);
}

describe('theme contrast (WCAG AA)', () => {
  it('keeps text tokens at 4.5:1 on bg0/bg1/bg2 in every theme', () => {
    for (const theme of THEMES) {
      for (const fg of ['--ap-text0', '--ap-text1', '--ap-text2']) {
        for (const bg of ['--ap-bg0', '--ap-bg1', '--ap-bg2']) {
          expect(
            contrast(theme.vars[fg] ?? '', theme.vars[bg] ?? ''),
            `${theme.id} ${fg} on ${bg}`,
          ).toBeGreaterThanOrEqual(4.5);
        }
      }
    }
  });

  it('keeps on-accent text at 4.5:1 and accent UI at 3:1 in every theme', () => {
    for (const theme of THEMES) {
      expect(
        contrast(theme.vars['--ap-on-accent'] ?? '', theme.vars['--ap-accent'] ?? ''),
        `${theme.id} on-accent`,
      ).toBeGreaterThanOrEqual(4.5);
      expect(
        contrast(theme.vars['--ap-accent'] ?? '', theme.vars['--ap-bg0'] ?? ''),
        `${theme.id} accent on bg0`,
      ).toBeGreaterThanOrEqual(3);
    }
  });
});
