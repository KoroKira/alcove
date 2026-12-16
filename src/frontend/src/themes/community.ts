import type { Theme } from './index';

/**
 * Community theme format v1 (issue #36, documented in docs/THEMES.md).
 *
 * A theme file is plain JSON data, never code or CSS: only whitelisted
 * `--ap-*` colour tokens with literal hex values survive validation.
 * Anything else (unknown token, url()/expression/var(), oversized file,
 * unexpected top-level key) is rejected as a whole, so importing a hostile
 * or broken file can never break the UI: the current theme stays applied
 * and the brand theme remains one click away.
 */

export const THEME_FORMAT = 'alcove-theme';
export const THEME_FORMAT_VERSION = 1;
/** Hard cap on the imported file size, checked before parsing. */
export const MAX_THEME_FILE_BYTES = 32 * 1024;
/** Hard cap on locally stored custom themes (builder + imported). */
export const MAX_CUSTOM_THEMES = 24;
export const CUSTOM_THEMES_KEY = 'alcove-custom-themes';

/** Every token a community theme may set. `-rgb` companions are derived. */
export const ALLOWED_THEME_TOKENS = [
  '--ap-sidebar-bg',
  '--ap-bg0', '--ap-bg1', '--ap-bg2', '--ap-bg3', '--ap-bg4',
  '--ap-text0', '--ap-text1', '--ap-text2',
  '--ap-accent', '--ap-accent2', '--ap-on-accent',
  '--ap-green', '--ap-red', '--ap-yellow', '--ap-orange',
  '--ap-overlay0',
] as const;

export type ThemeToken = (typeof ALLOWED_THEME_TOKENS)[number];

const ALLOWED = new Set<string>(ALLOWED_THEME_TOKENS);
/** Minimum viable theme; missing optional tokens inherit the brand base. */
const REQUIRED_TOKENS: ThemeToken[] = ['--ap-bg0', '--ap-text0', '--ap-accent'];
const TOP_LEVEL_KEYS = new Set(['format', 'version', 'name', 'author', 'description', 'dark', 'tokens']);
const HEX_RE = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;
// Names/descriptions are rendered as text, but keep markup and control
// characters out of stored data anyway (defense in depth, cheap to check).
const UNSAFE_TEXT_RE = /[<>\u0000-\u001f\u007f]/;

export interface ParsedCommunityTheme {
  name: string;
  author?: string;
  description?: string;
  dark: boolean;
  tokens: Partial<Record<ThemeToken, string>>;
}

export interface ThemeValidationError {
  code:
    | 'too-large' | 'invalid-json' | 'not-an-object' | 'unknown-key'
    | 'bad-format' | 'unsupported-version' | 'bad-name' | 'bad-author'
    | 'bad-description' | 'bad-dark' | 'bad-tokens' | 'unknown-token'
    | 'bad-token-value' | 'missing-token' | 'low-contrast';
  /** Offending key/token when applicable, for the error message. */
  detail?: string;
}

export type ThemeParseResult =
  | { ok: true; theme: ParsedCommunityTheme }
  | { ok: false; errors: ThemeValidationError[] };

function normalizeHex(value: string): string {
  const hex = value.toLowerCase();
  if (hex.length === 4) {
    return `#${hex[1]}${hex[1]}${hex[2]}${hex[2]}${hex[3]}${hex[3]}`;
  }
  return hex;
}

function cleanText(value: unknown, max: number): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!trimmed || trimmed.length > max || UNSAFE_TEXT_RE.test(trimmed)) return null;
  return trimmed;
}

/**
 * Contrast minimums (issue #36): WCAG AA 4.5:1 for every text token on
 * the main surfaces and for text on the accent, 3:1 for the accent
 * itself as a UI component (WCAG 1.4.11). A theme that would make text
 * unreadable is rejected as a whole, like any other invalid file.
 */
export const CONTRAST_MINIMUMS: ReadonlyArray<{
  fg: ThemeToken; bg: ThemeToken; min: number;
}> = [
  { fg: '--ap-text0', bg: '--ap-bg0', min: 4.5 },
  { fg: '--ap-text0', bg: '--ap-bg1', min: 4.5 },
  { fg: '--ap-text1', bg: '--ap-bg0', min: 4.5 },
  { fg: '--ap-text1', bg: '--ap-bg1', min: 4.5 },
  { fg: '--ap-text2', bg: '--ap-bg0', min: 4.5 },
  { fg: '--ap-text2', bg: '--ap-bg1', min: 4.5 },
  { fg: '--ap-on-accent', bg: '--ap-accent', min: 4.5 },
  { fg: '--ap-accent', bg: '--ap-bg0', min: 3 },
];

function relativeLuminance(hex: string): number {
  const n = parseInt(normalizeHex(hex).slice(1), 16);
  const channel = (v: number) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel((n >> 16) & 255)
    + 0.7152 * channel((n >> 8) & 255)
    + 0.0722 * channel(n & 255);
}

/** WCAG contrast ratio between two literal hex colours (1 to 21). */
export function contrastRatio(a: string, b: string): number {
  const la = relativeLuminance(a);
  const lb = relativeLuminance(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

/**
 * Check every contrast minimum whose two tokens are present. Pairs with
 * an omitted token are skipped here (it inherits the brand base); the
 * import flow re-checks the materialized theme so inherited tokens are
 * covered too.
 */
export function checkThemeContrast(
  vars: Partial<Record<ThemeToken, string>>,
): ThemeValidationError[] {
  const errors: ThemeValidationError[] = [];
  for (const { fg, bg, min } of CONTRAST_MINIMUMS) {
    const fgValue = vars[fg];
    const bgValue = vars[bg];
    if (!fgValue || !bgValue) continue;
    const ratio = contrastRatio(fgValue, bgValue);
    if (ratio < min) {
      errors.push({
        code: 'low-contrast',
        detail: `${fg} / ${bg} (${ratio.toFixed(2)}:1 < ${min}:1)`,
      });
    }
  }
  return errors;
}

/** Validate an already-parsed JSON value against the v1 schema. */
export function validateCommunityTheme(raw: unknown): ThemeParseResult {
  const errors: ThemeValidationError[] = [];
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    return { ok: false, errors: [{ code: 'not-an-object' }] };
  }
  const obj = raw as Record<string, unknown>;
  for (const key of Object.keys(obj)) {
    if (!TOP_LEVEL_KEYS.has(key)) errors.push({ code: 'unknown-key', detail: key });
  }
  if (obj.format !== THEME_FORMAT) errors.push({ code: 'bad-format' });
  if (obj.version !== THEME_FORMAT_VERSION) {
    errors.push({ code: 'unsupported-version', detail: String(obj.version ?? '') });
  }
  const name = cleanText(obj.name, 60);
  if (!name) errors.push({ code: 'bad-name' });
  let author: string | undefined;
  if (obj.author !== undefined) {
    author = cleanText(obj.author, 60) ?? undefined;
    if (!author) errors.push({ code: 'bad-author' });
  }
  let description: string | undefined;
  if (obj.description !== undefined) {
    description = cleanText(obj.description, 280) ?? undefined;
    if (!description) errors.push({ code: 'bad-description' });
  }
  if (typeof obj.dark !== 'boolean') errors.push({ code: 'bad-dark' });

  const tokens: Partial<Record<ThemeToken, string>> = {};
  if (typeof obj.tokens !== 'object' || obj.tokens === null || Array.isArray(obj.tokens)) {
    errors.push({ code: 'bad-tokens' });
  } else {
    const entries = Object.entries(obj.tokens as Record<string, unknown>);
    if (entries.length > ALLOWED_THEME_TOKENS.length) {
      errors.push({ code: 'bad-tokens' });
    }
    for (const [key, value] of entries) {
      if (!ALLOWED.has(key)) {
        errors.push({ code: 'unknown-token', detail: key });
      } else if (typeof value !== 'string' || !HEX_RE.test(value.trim())) {
        // Rejects url(...), expression(...), var(...), named colours,
        // gradients and anything that is not a literal hex colour.
        errors.push({ code: 'bad-token-value', detail: key });
      } else {
        tokens[key as ThemeToken] = normalizeHex(value.trim());
      }
    }
    for (const required of REQUIRED_TOKENS) {
      if (!(required in tokens) && !errors.some(e => e.detail === required)) {
        errors.push({ code: 'missing-token', detail: required });
      }
    }
    errors.push(...checkThemeContrast(tokens));
  }

  if (errors.length > 0 || !name || typeof obj.dark !== 'boolean') {
    return { ok: false, errors };
  }
  return {
    ok: true,
    theme: {
      name,
      ...(author ? { author } : {}),
      ...(description ? { description } : {}),
      dark: obj.dark,
      tokens,
    },
  };
}

/** Parse + validate the raw text of an imported theme file. */
export function parseCommunityThemeFile(text: string): ThemeParseResult {
  if (new TextEncoder().encode(text).length > MAX_THEME_FILE_BYTES) {
    return { ok: false, errors: [{ code: 'too-large' }] };
  }
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    return { ok: false, errors: [{ code: 'invalid-json' }] };
  }
  return validateCommunityTheme(raw);
}

function slugify(name: string): string {
  const slug = name.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40);
  return slug || 'theme';
}

/**
 * Turn a validated theme into a full Theme: tokens the file omits inherit
 * the brand base matching its dark/light mode, so every `--ap-*` var the
 * UI reads is always a sane hex colour.
 */
export function materializeCommunityTheme(parsed: ParsedCommunityTheme, brandBase: Theme): Theme {
  const vars: Record<string, string> = {};
  for (const token of ALLOWED_THEME_TOKENS) {
    vars[token] = parsed.tokens[token] ?? brandBase.vars[token] ?? '#888888';
  }
  return {
    id: `custom-${slugify(parsed.name)}-${Date.now().toString(36)}`,
    name: parsed.name,
    ...(parsed.author ? { author: parsed.author } : {}),
    ...(parsed.description ? { description: parsed.description } : {}),
    source: 'imported',
    dark: parsed.dark,
    swatches: [
      vars['--ap-bg0'] ?? '#888888',
      vars['--ap-accent'] ?? '#888888',
      vars['--ap-accent2'] ?? '#888888',
      vars['--ap-green'] ?? '#888888',
    ],
    vars,
  };
}

/** Serialize any theme (preset, builder or imported) to the v1 file format. */
export function serializeTheme(theme: Theme): string {
  const tokens: Record<string, string> = {};
  for (const token of ALLOWED_THEME_TOKENS) {
    const value = theme.vars[token];
    if (value && HEX_RE.test(value)) tokens[token] = normalizeHex(value);
  }
  return JSON.stringify({
    format: THEME_FORMAT,
    version: THEME_FORMAT_VERSION,
    name: theme.name,
    ...(theme.author ? { author: theme.author } : {}),
    ...(theme.description ? { description: theme.description } : {}),
    dark: theme.dark,
    tokens,
  }, null, 2) + '\n';
}

export function themeFileName(theme: Theme): string {
  return `${slugify(theme.name)}.alcove-theme.json`;
}

/** Trigger a browser download of the theme file. No network involved. */
export function downloadTheme(theme: Theme): void {
  const blob = new Blob([serializeTheme(theme)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = themeFileName(theme);
  a.click();
  URL.revokeObjectURL(url);
}

/**
 * Re-validate one stored custom theme. Storage is user-writable (devtools,
 * older app versions), so nothing read back is trusted: invalid entries
 * are dropped instead of applied.
 */
export function sanitizeStoredTheme(raw: unknown): Theme | null {
  if (typeof raw !== 'object' || raw === null) return null;
  const obj = raw as Record<string, unknown>;
  const name = cleanText(obj.name, 60);
  if (!name || typeof obj.id !== 'string' || !/^custom-[a-z0-9-]+$/i.test(obj.id)) return null;
  if (typeof obj.dark !== 'boolean') return null;
  if (typeof obj.vars !== 'object' || obj.vars === null) return null;
  const vars: Record<string, string> = {};
  for (const [key, value] of Object.entries(obj.vars as Record<string, unknown>)) {
    if (key.endsWith('-rgb')) continue; // derived on apply, never stored-trusted
    if (!ALLOWED.has(key)) return null;
    if (typeof value !== 'string' || !HEX_RE.test(value.trim())) return null;
    vars[key] = normalizeHex(value.trim());
  }
  for (const required of REQUIRED_TOKENS) {
    if (!(required in vars)) return null;
  }
  const author = obj.author === undefined ? undefined : cleanText(obj.author, 60) ?? undefined;
  const description = obj.description === undefined
    ? undefined : cleanText(obj.description, 280) ?? undefined;
  return {
    id: obj.id,
    name,
    ...(author ? { author } : {}),
    ...(description ? { description } : {}),
    source: obj.source === 'imported' ? 'imported' : 'builder',
    dark: obj.dark,
    swatches: [
      vars['--ap-bg0'] ?? '#888888',
      vars['--ap-accent'] ?? '#888888',
      vars['--ap-accent2'] ?? vars['--ap-accent'] ?? '#888888',
      vars['--ap-green'] ?? vars['--ap-accent'] ?? '#888888',
    ],
    vars,
  };
}

export function loadCustomThemes(): Theme[] {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(CUSTOM_THEMES_KEY) ?? '[]');
    if (!Array.isArray(raw)) return [];
    return raw.map(sanitizeStoredTheme).filter((t): t is Theme => t !== null)
      .slice(0, MAX_CUSTOM_THEMES);
  } catch {
    return [];
  }
}

export function saveCustomThemes(themes: Theme[]): void {
  const clean = themes.map(sanitizeStoredTheme).filter((t): t is Theme => t !== null)
    .slice(0, MAX_CUSTOM_THEMES);
  localStorage.setItem(CUSTOM_THEMES_KEY, JSON.stringify(clean));
}
