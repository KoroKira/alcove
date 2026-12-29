import { describe, expect, it } from 'vitest';
import fr from './locales/fr.json';
import en from './locales/en.json';
import de from './locales/de.json';
import es from './locales/es.json';
import zhCN from './locales/zh-CN.json';
import { checkLocales, flatten, type LocaleTree } from './localeQuality.mjs';

/**
 * Mechanical i18n quality gate (issues #29/#30). This guards against
 * placeholder drift, truncated translations, punctuation errors, product
 * term drift and newly untranslated strings. It is NOT a native-speaker
 * review: es and zh-CN still need one (see docs/i18n-glossary.md).
 * Standalone equivalent: node scripts/check-i18n-quality.mjs
 */

const realLocales = {
  fr: flatten(fr as LocaleTree),
  en: flatten(en as LocaleTree),
  de: flatten(de as LocaleTree),
  es: flatten(es as LocaleTree),
  'zh-CN': flatten(zhCN as LocaleTree),
};

type FlatLocales = Record<string, Record<string, string>>;

function cloneLocales(): FlatLocales {
  return Object.fromEntries(
    Object.entries(realLocales).map(([code, flat]) => [code, { ...flat }]),
  );
}

function get(locales: FlatLocales, locale: string, key: string): string {
  const value = locales[locale]?.[key];
  if (value === undefined) throw new Error(`missing ${locale}:${key}`);
  return value;
}

function set(locales: FlatLocales, locale: string, key: string, value: string): void {
  const flat = locales[locale];
  if (!flat) throw new Error(`missing locale ${locale}`);
  flat[key] = value;
}

function rulesFor(locales: FlatLocales, locale: string, key: string) {
  return checkLocales(locales)
    .filter((issue) => issue.locale === locale && issue.key === key)
    .map((issue) => issue.rule);
}

describe('i18n quality gate', () => {
  it("passes on the shipped locales (2503 keys each)", () => {
    for (const flat of Object.values(realLocales)) {
      expect(Object.keys(flat)).toHaveLength(2503);
      const keys = (locale: Record<string, string>) =>
        Object.keys(locale).filter(key => key.startsWith('consolidation.')).sort();
      expect(keys(flat)).toEqual(keys(realLocales.en));
      expect(keys(flat)).toHaveLength(23);
    }
    expect(checkLocales(realLocales)).toEqual([]);
  });

  it('fails when a placeholder is broken or dropped', () => {
    const locales = cloneLocales();
    const key = 'dashboard.resultsCount';
    set(locales, 'es', key, '{{cuenta}} pad(s)');
    expect(rulesFor(locales, 'es', key)).toContain('placeholders');

    const dropped = cloneLocales();
    set(dropped, 'zh-CN', key, '个 pad');
    expect(rulesFor(dropped, 'zh-CN', key)).toContain('placeholders');
  });

  it('fails on a string left identical to English outside the allowlist', () => {
    const locales = cloneLocales();
    set(locales, 'es', 'nav.home', get(locales, 'en', 'nav.home'));
    expect(rulesFor(locales, 'es', 'nav.home')).toContain('identical-to-en');
  });

  it('fails on a truncated translation (dropped sentence, aberrant length)', () => {
    const locales = cloneLocales();
    set(locales, 'es', 'search.aiTooltip', 'Búsqueda semántica.');
    const rules = rulesFor(locales, 'es', 'search.aiTooltip');
    expect(rules).toContain('dropped-sentence');
    expect(rules).toContain('length-ratio');
  });

  it('fails on es punctuation without inverted marks', () => {
    const locales = cloneLocales();
    set(locales, 'es', 'contextMenu.deleteConfirm', 'Seguro que quieres eliminar "{{name}}"?');
    expect(rulesFor(locales, 'es', 'contextMenu.deleteConfirm'))
      .toContain('es-inverted-question');
  });

  it('fails on zh-CN corner quotes, half-width punctuation and Pad casing', () => {
    const locales = cloneLocales();
    set(locales, 'zh-CN', 'share.titlePad', '分享「{{name}}」');
    expect(rulesFor(locales, 'zh-CN', 'share.titlePad')).toContain('zh-corner-quotes');

    const ascii = cloneLocales();
    set(ascii, 'zh-CN', 'ai.examplesLabel', '示例: 点击填入');
    expect(rulesFor(ascii, 'zh-CN', 'ai.examplesLabel')).toContain('zh-ascii-punct');

    const casing = cloneLocales();
    set(casing, 'zh-CN', 'tabs.newPad', '新建 Pad');
    expect(rulesFor(casing, 'zh-CN', 'tabs.newPad')).toContain('zh-pad-case');
  });

  it('fails when a pinned type label drifts from the glossary', () => {
    const locales = cloneLocales();
    set(locales, 'es', 'templates.padType_canvas', 'Lienzo');
    expect(rulesFor(locales, 'es', 'templates.padType_canvas')).toContain('type-label');
  });

  it('fails when a plural pair collapses outside zh-CN', () => {
    const locales = cloneLocales();
    set(locales, 'de', 'digest.padCount_one', get(locales, 'de', 'digest.padCount_other'));
    expect(rulesFor(locales, 'de', 'digest.padCount_one')).toContain('plural-collapsed');
  });

  it('fails on HTML, number and Alcove drift', () => {
    const locales = cloneLocales();
    set(locales, 'es', 'auth.description', get(locales, 'es', 'auth.description').replace('<strong>', ''));
    expect(rulesFor(locales, 'es', 'auth.description')).toContain('html-tags');

    const numbers = cloneLocales();
    set(numbers, 'es', 'invitations.hint', get(numbers, 'es', 'invitations.hint').replace('7', '30'));
    expect(rulesFor(numbers, 'es', 'invitations.hint')).toContain('numbers');

    const brand = cloneLocales();
    set(brand, 'zh-CN', 'nav.add', get(brand, 'zh-CN', 'nav.add').replace('Alcove', 'Alkove'));
    expect(rulesFor(brand, 'zh-CN', 'nav.add')).toContain('product-term-alcove');
  });
});
