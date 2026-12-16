import { describe, expect, it } from 'vitest';
import {
  checkThemeContrast, parseCommunityThemeFile, serializeTheme,
  validateCommunityTheme, type ThemeToken,
} from './community';
import { GALLERY_THEME_FILES, GALLERY_THEMES, galleryStoredId } from './gallery';

describe('bundled community gallery (issue #36)', () => {
  it('ships example themes that all pass v1 validation', () => {
    expect(GALLERY_THEME_FILES.length).toBeGreaterThanOrEqual(3);
    for (const file of GALLERY_THEME_FILES) {
      const result = validateCommunityTheme(file);
      expect(result.ok, JSON.stringify(file)).toBe(true);
    }
    // Nothing was silently dropped while materializing.
    expect(GALLERY_THEMES).toHaveLength(GALLERY_THEME_FILES.length);
    expect(GALLERY_THEMES.map(t => t.name)).toContain('Forêt Calme');
  });

  it('every gallery theme meets the contrast minimums on its full palette', () => {
    for (const theme of GALLERY_THEMES) {
      expect(
        checkThemeContrast(theme.vars as Partial<Record<ThemeToken, string>>),
        theme.name,
      ).toEqual([]);
    }
  });

  it('gallery themes round-trip through the shareable file format', () => {
    for (const theme of GALLERY_THEMES) {
      const parsed = parseCommunityThemeFile(serializeTheme(theme));
      expect(parsed.ok, theme.name).toBe(true);
      if (parsed.ok) {
        expect(parsed.theme.name).toBe(theme.name);
        expect(parsed.theme.author).toBe(theme.author);
      }
    }
  });

  it('keeps the Alcove violet reserved for the brand themes', () => {
    for (const theme of GALLERY_THEMES) {
      expect(theme.vars['--ap-accent']).not.toBe('#534ab7');
      expect(theme.vars['--ap-accent']).not.toBe('#afa9ec');
      expect(theme.id).toMatch(/^gallery-/);
      expect(galleryStoredId(theme)).toBe(`custom-${theme.id}`);
    }
  });
});
