import { afterEach, describe, expect, it } from 'vitest';
import {
  ALLOWED_THEME_TOKENS, MAX_CUSTOM_THEMES, MAX_THEME_FILE_BYTES,
  checkThemeContrast, contrastRatio, loadCustomThemes,
  materializeCommunityTheme, parseCommunityThemeFile,
  sanitizeStoredTheme, saveCustomThemes, serializeTheme,
  validateCommunityTheme, type ThemeToken,
} from './community';
import { THEMES, applyTheme, getTheme, loadSavedTheme, resolveTheme } from './index';

const validFile = {
  format: 'alcove-theme',
  version: 1,
  name: 'Forêt Calme',
  author: 'communauté',
  description: 'Verts mats.',
  dark: true,
  tokens: {
    '--ap-bg0': '#1B221D',
    '--ap-text0': '#e6ede7',
    '--ap-accent': '#7fb069',
  },
};

const codes = (raw: unknown) => {
  const r = validateCommunityTheme(raw);
  return r.ok ? [] : r.errors.map(e => e.code);
};

afterEach(() => localStorage.clear());

describe('community theme format v1', () => {
  it('accepts a minimal valid theme and normalizes hex', () => {
    const r = validateCommunityTheme(validFile);
    expect(r.ok).toBe(true);
    if (r.ok) {
      expect(r.theme.name).toBe('Forêt Calme');
      expect(r.theme.tokens['--ap-bg0']).toBe('#1b221d');
    }
  });

  it('expands short hex and fills missing tokens from the brand base', () => {
    const r = validateCommunityTheme({
      ...validFile,
      tokens: { '--ap-bg0': '#123', '--ap-text0': '#eee', '--ap-accent': '#afa9ec' },
    });
    expect(r.ok).toBe(true);
    if (!r.ok) return;
    const theme = materializeCommunityTheme(r.theme, getTheme('pad-dark'));
    expect(theme.vars['--ap-bg0']).toBe('#112233');
    expect(theme.vars['--ap-sidebar-bg']).toBe(getTheme('pad-dark').vars['--ap-sidebar-bg']);
    for (const token of ALLOWED_THEME_TOKENS) {
      expect(theme.vars[token], token).toMatch(/^#[0-9a-f]{6}$/);
    }
    expect(theme.source).toBe('imported');
    expect(theme.id).toMatch(/^custom-foret-calme-/);
  });

  it('rejects unknown tokens, including -rgb companions and other namespaces', () => {
    for (const token of ['--ap-bg0-rgb', '--evil', '--ap-z-modal', 'background']) {
      expect(codes({
        ...validFile,
        tokens: { ...validFile.tokens, [token]: '#ffffff' },
      })).toContain('unknown-token');
    }
  });

  it('rejects dangerous or non-hex values', () => {
    const bad = [
      'url(https://evil.example/x.png)', 'expression(alert(1))',
      'var(--ap-accent)', 'red', 'linear-gradient(red, blue)',
      '#fff; background:url(x)', '#12345', '#gggggg', '', ' #12 ',
      'rgba(0,0,0,0.5)', 'hsl(120 50% 50%)',
    ];
    for (const value of bad) {
      expect(codes({
        ...validFile,
        tokens: { ...validFile.tokens, '--ap-bg0': value },
      }), value).toContain('bad-token-value');
    }
    // Non-string values too.
    expect(codes({
      ...validFile,
      tokens: { ...validFile.tokens, '--ap-bg0': 42 },
    })).toContain('bad-token-value');
  });

  it('rejects missing required tokens and bad metadata', () => {
    expect(codes({ ...validFile, tokens: { '--ap-bg0': '#000000' } }))
      .toEqual(expect.arrayContaining(['missing-token']));
    expect(codes({ ...validFile, format: 'other' })).toContain('bad-format');
    expect(codes({ ...validFile, version: 2 })).toContain('unsupported-version');
    expect(codes({ ...validFile, version: '1' })).toContain('unsupported-version');
    expect(codes({ ...validFile, name: '' })).toContain('bad-name');
    expect(codes({ ...validFile, name: '<script>alert(1)</script>' })).toContain('bad-name');
    expect(codes({ ...validFile, name: 'x'.repeat(61) })).toContain('bad-name');
    expect(codes({ ...validFile, author: 'a'.repeat(61) })).toContain('bad-author');
    expect(codes({ ...validFile, description: 'd'.repeat(281) })).toContain('bad-description');
    expect(codes({ ...validFile, dark: 'yes' })).toContain('bad-dark');
    expect(codes({ ...validFile, css: 'body{display:none}' })).toContain('unknown-key');
    expect(codes(null)).toContain('not-an-object');
    expect(codes([validFile])).toContain('not-an-object');
    expect(codes('alcove-theme')).toContain('not-an-object');
  });

  it('rejects oversized and unparsable files before applying anything', () => {
    expect(parseCommunityThemeFile('{not json')).toEqual({
      ok: false, errors: [{ code: 'invalid-json' }],
    });
    const big = JSON.stringify({ ...validFile, description: 'x'.repeat(MAX_THEME_FILE_BYTES) });
    const r = parseCommunityThemeFile(big);
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.errors[0]?.code).toBe('too-large');
  });

  it('round-trips export -> import for presets and custom themes', () => {
    for (const preset of THEMES) {
      const r = parseCommunityThemeFile(serializeTheme(preset));
      expect(r.ok, preset.id).toBe(true);
      if (r.ok) {
        expect(r.theme.name).toBe(preset.name);
        expect(r.theme.dark).toBe(preset.dark);
        expect(Object.keys(r.theme.tokens).sort())
          .toEqual([...ALLOWED_THEME_TOKENS].sort());
      }
    }
  });
});

describe('stored custom themes are never trusted', () => {
  it('drops tampered entries and keeps valid ones', () => {
    const good = materializeCommunityTheme(
      (validateCommunityTheme(validFile) as { ok: true; theme: never }).theme,
      getTheme('pad-dark'),
    );
    localStorage.setItem('alcove-custom-themes', JSON.stringify([
      good,
      { ...good, id: 'custom-evil', vars: { ...good.vars, '--ap-bg0': 'url(evil)' } },
      { ...good, id: 'pad-dark' },
      { ...good, id: 'custom-x', vars: { ...good.vars, '--ap-z-modal': '#000000' } },
      'garbage',
    ]));
    const loaded = loadCustomThemes();
    expect(loaded.map(t => t.id)).toEqual([good.id]);
  });

  it('caps the number of stored themes', () => {
    const themes = Array.from({ length: MAX_CUSTOM_THEMES + 5 }, (_, i) => ({
      id: `custom-t${i}`, name: `T${i}`, dark: true,
      swatches: ['#000000', '#111111', '#222222', '#333333'] as [string, string, string, string],
      vars: { '--ap-bg0': '#000000', '--ap-text0': '#ffffff', '--ap-accent': '#534ab7' },
    }));
    saveCustomThemes(themes);
    expect(loadCustomThemes()).toHaveLength(MAX_CUSTOM_THEMES);
  });

  it('sanitizeStoredTheme strips -rgb companions', () => {
    const t = sanitizeStoredTheme({
      id: 'custom-a', name: 'A', dark: false,
      vars: {
        '--ap-bg0': '#ffffff', '--ap-text0': '#111111',
        '--ap-accent': '#534ab7', '--ap-accent-rgb': '83,74,183',
      },
    });
    expect(t?.vars).not.toHaveProperty('--ap-accent-rgb');
  });
});

describe('saved theme resolution falls back to the brand theme', () => {
  it('resolves a stored custom theme after reload', () => {
    const theme = materializeCommunityTheme(
      (validateCommunityTheme(validFile) as { ok: true; theme: never }).theme,
      getTheme('pad-dark'),
    );
    saveCustomThemes([theme]);
    localStorage.setItem('alcove-theme', theme.id);
    localStorage.setItem('alcove-theme-v2', '1');
    expect(loadSavedTheme().id).toBe(theme.id);
    expect(resolveTheme(theme.id).dark).toBe(true);
  });

  it('falls back to Alcove Clair when the saved custom theme is gone or invalid', () => {
    localStorage.setItem('alcove-theme-v2', '1');
    localStorage.setItem('alcove-theme', 'custom-deleted');
    expect(loadSavedTheme().id).toBe('pad-light');
    localStorage.setItem('alcove-custom-themes', '[{"id":"custom-deleted"}]');
    expect(loadSavedTheme().id).toBe('pad-light');
    expect(resolveTheme('custom-deleted').id).toBe('pad-light');
  });

  it('applyTheme only writes whitelisted hex tokens', () => {
    applyTheme({
      id: 'custom-hostile', name: 'Hostile', dark: true,
      swatches: ['#000000', '#111111', '#222222', '#333333'],
      vars: {
        '--ap-bg0': 'url(https://evil.example)',
        '--ap-text0': '#eeeeee',
        '--ap-accent': '#534ab7',
        '--ap-z-modal': '99999',
      } as Record<string, string>,
    });
    const root = document.documentElement;
    // Invalid bg0 falls back to the brand dark surface, never the payload.
    expect(root.style.getPropertyValue('--ap-bg0'))
      .toBe(getTheme('pad-dark').vars['--ap-bg0']);
    expect(root.style.getPropertyValue('--ap-z-modal')).toBe('');
    expect(root.style.getPropertyValue('--ap-accent')).toBe('#534ab7');
    expect(root.style.getPropertyValue('--ap-accent-rgb')).toBe('83,74,183');
  });
});

describe('contrast minimums (issue #36)', () => {
  it('computes WCAG ratios', () => {
    expect(contrastRatio('#000000', '#ffffff')).toBeCloseTo(21, 5);
    expect(contrastRatio('#534ab7', '#534ab7')).toBeCloseTo(1, 5);
    expect(contrastRatio('#ffffff', '#534ab7'))
      .toBeCloseTo(contrastRatio('#534ab7', '#ffffff'), 10);
  });

  it('rejects a theme whose text is unreadable on its surface', () => {
    expect(codes({
      ...validFile,
      tokens: { '--ap-bg0': '#888888', '--ap-text0': '#777777', '--ap-accent': '#111111' },
    })).toContain('low-contrast');
  });

  it('rejects an accent that disappears into the background', () => {
    // Brand violet on a dark blue-grey surface is only 2.33:1 (< 3:1).
    expect(codes({
      ...validFile,
      tokens: { '--ap-bg0': '#112233', '--ap-text0': '#eeeeee', '--ap-accent': '#534ab7' },
    })).toContain('low-contrast');
  });

  it('rejects unreadable text on the accent', () => {
    expect(codes({
      ...validFile,
      tokens: {
        ...validFile.tokens,
        '--ap-accent': '#7fb069', '--ap-on-accent': '#8fbf7a',
      },
    })).toContain('low-contrast');
  });

  it('checks inherited tokens on the materialized palette', () => {
    // File itself is fine, but omitted text tokens inherit the dark
    // brand base and would be unreadable on this light custom surface.
    const result = validateCommunityTheme({
      ...validFile,
      tokens: { '--ap-bg0': '#f5f5f5', '--ap-text0': '#222222', '--ap-accent': '#534ab7' },
    });
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    const theme = materializeCommunityTheme(result.theme, getTheme('pad-dark'));
    const errors = checkThemeContrast(theme.vars as Partial<Record<ThemeToken, string>>);
    expect(errors.map(e => e.code)).toContain('low-contrast');
    expect(errors.some(e => e.detail?.startsWith('--ap-text1'))).toBe(true);
  });
});
