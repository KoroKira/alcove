import { describe, expect, it } from 'vitest';
import fr from './locales/fr.json';
import en from './locales/en.json';
import de from './locales/de.json';
import es from './locales/es.json';
import zhCN from './locales/zh-CN.json';
import { LANGUAGES } from './index';

type Tree = { [key: string]: string | Tree };

function flatten(tree: Tree, prefix = ''): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(tree)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (typeof value === 'string') out[path] = value;
    else Object.assign(out, flatten(value, path));
  }
  return out;
}

const locales = { fr, en, de, es, 'zh-CN': zhCN } as const;
const reference = flatten(fr as Tree);

describe('locale parity', () => {
  it('exposes every locale in the language picker', () => {
    expect(Object.keys(LANGUAGES).sort()).toEqual(Object.keys(locales).sort());
  });

  for (const [code, tree] of Object.entries(locales)) {
    it(`${code} has exactly the reference keys and placeholders`, () => {
      const flat = flatten(tree as Tree);
      expect(Object.keys(flat).sort()).toEqual(Object.keys(reference).sort());
      for (const [key, value] of Object.entries(flat)) {
        const placeholders = (s: string) => [...s.matchAll(/\{\{(\w+)\}\}/g)].map(m => m[1]).sort();
        expect(placeholders(value), `${code}:${key}`).toEqual(placeholders(reference[key] ?? ''));
        expect(value.trim(), `${code}:${key}`).not.toBe('');
      }
    });
  }
});
