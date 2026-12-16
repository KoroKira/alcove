import { getTheme, type Theme } from './index';
import {
  checkThemeContrast, materializeCommunityTheme, validateCommunityTheme,
  type ThemeToken,
} from './community';

/**
 * Bundled community gallery (issue #36).
 *
 * These are ordinary `alcove-theme` v1 files shipped with the app as
 * proof that the format works end to end: each entry below is validated
 * by the exact same code path as a user-imported file (schema, token
 * whitelist, contrast minimums), then materialized against the brand
 * base. There is no gallery server and no submission endpoint; applying
 * a gallery theme stores it locally like an imported file, and its file
 * can be downloaded and shared as-is. To contribute a theme, open a PR
 * adding one entry here (matte surfaces, one restrained accent, AA text
 * contrast) or simply share the exported file.
 */
export const GALLERY_THEME_FILES: unknown[] = [
  {
    format: 'alcove-theme',
    version: 1,
    name: 'Forêt Calme',
    author: 'communauté',
    description: 'Matte greens, discreet accent.',
    dark: true,
    tokens: {
      '--ap-sidebar-bg': '#141a16',
      '--ap-bg0': '#1b221d',
      '--ap-bg1': '#161c18',
      '--ap-bg2': '#27312a',
      '--ap-bg3': '#39463d',
      '--ap-bg4': '#4d5d52',
      '--ap-text0': '#e6ede7',
      '--ap-text1': '#c9d4cb',
      '--ap-text2': '#a7b5aa',
      '--ap-accent': '#7fb069',
      '--ap-accent2': '#a3c585',
      '--ap-on-accent': '#141a16',
      '--ap-green': '#7fb069',
      '--ap-red': '#e07a6b',
      '--ap-yellow': '#d9b45b',
      '--ap-orange': '#d98c5f',
      '--ap-overlay0': '#5d6f63',
    },
  },
  {
    format: 'alcove-theme',
    version: 1,
    name: 'Papier Sépia',
    author: 'communauté',
    description: 'Warm paper, sepia ink, clay accent.',
    dark: false,
    tokens: {
      '--ap-sidebar-bg': '#efe6d8',
      '--ap-bg0': '#f7f2e9',
      '--ap-bg1': '#fffaf0',
      '--ap-bg2': '#ece2d2',
      '--ap-bg3': '#d8cbb6',
      '--ap-bg4': '#b3a284',
      '--ap-text0': '#33302a',
      '--ap-text1': '#55504a',
      '--ap-text2': '#6e675c',
      '--ap-accent': '#9a5b2e',
      '--ap-accent2': '#7d6a4f',
      '--ap-on-accent': '#ffffff',
      '--ap-green': '#4d7c3a',
      '--ap-red': '#b03a2e',
      '--ap-yellow': '#9a6b12',
      '--ap-orange': '#b45f26',
      '--ap-overlay0': '#8a7f6d',
    },
  },
  {
    format: 'alcove-theme',
    version: 1,
    name: 'Ardoise',
    author: 'communauté',
    description: 'Slate grey, steel-blue accent.',
    dark: true,
    tokens: {
      '--ap-sidebar-bg': '#141920',
      '--ap-bg0': '#1c2128',
      '--ap-bg1': '#171b21',
      '--ap-bg2': '#262d38',
      '--ap-bg3': '#39434f',
      '--ap-bg4': '#4d5a69',
      '--ap-text0': '#e3e8ee',
      '--ap-text1': '#c3ccd6',
      '--ap-text2': '#9aa7b5',
      '--ap-accent': '#7aa2c4',
      '--ap-accent2': '#a8c3dc',
      '--ap-on-accent': '#10151c',
      '--ap-green': '#7fb069',
      '--ap-red': '#e07a6b',
      '--ap-yellow': '#d9b45b',
      '--ap-orange': '#d98c5f',
      '--ap-overlay0': '#5d6b7a',
    },
  },
];

function slugify(name: string): string {
  return name.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'theme';
}

/**
 * Gallery themes ready to preview/apply. An entry that fails validation
 * or contrast is dropped rather than shown broken; the test suite
 * asserts every shipped entry survives, so a bad palette cannot merge
 * unnoticed.
 */
export const GALLERY_THEMES: Theme[] = GALLERY_THEME_FILES.flatMap(file => {
  const result = validateCommunityTheme(file);
  if (!result.ok) return [];
  const theme = materializeCommunityTheme(
    result.theme,
    getTheme(result.theme.dark ? 'pad-dark' : 'pad-light'),
  );
  if (checkThemeContrast(theme.vars as Partial<Record<ThemeToken, string>>).length > 0) {
    return [];
  }
  return [{ ...theme, id: `gallery-${slugify(theme.name)}` }];
});

/** Stable local id a gallery theme gets once applied (stored custom theme). */
export function galleryStoredId(theme: Theme): string {
  return `custom-${theme.id}`;
}
