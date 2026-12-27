import { describe, expect, it } from 'vitest';
import { ALCOVE_VIOLET, mermaidThemeVariables } from './mermaidTheme';

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map(c => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
}
function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi! + 0.05) / (lo! + 0.05);
}

describe('mermaid theme (mobile audit 2026-12-27)', () => {
  it.each([false, true])('dark=%s: matte violet border, node text readable (AA 4.5:1 and more)', (dark) => {
    const v = mermaidThemeVariables(dark);
    expect(v.darkMode).toBe(dark);
    expect(v.primaryBorderColor).toBe(ALCOVE_VIOLET);
    const pairs: Array<[string, string]> = [['primaryTextColor', 'primaryColor'], ['secondaryTextColor', 'secondaryColor'], ['tertiaryTextColor', 'tertiaryColor'], ['textColor', 'background']];
    for (const [text, fill] of pairs) {
      expect(contrast(v[text] as string, v[fill] as string)).toBeGreaterThan(7);
    }
    expect(contrast(v.lineColor as string, v.background as string)).toBeGreaterThan(3);
  });
});
