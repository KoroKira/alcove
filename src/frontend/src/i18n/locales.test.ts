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

describe('anti-slop: no colour emoji in UI strings', () => {
  // Typographic check/cross marks (✓ ✗ ✕) stay; pictographic emoji do not.
  const colourEmoji = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{26FF}\u{2702}-\u{27BF}\u{2B00}-\u{2BFF}]/u;
  for (const [code, tree] of Object.entries(locales)) {
    it(`${code} strings carry no pictographic emoji`, () => {
      for (const [key, value] of Object.entries(flatten(tree as Tree))) {
        const stripped = value.replace(/[✓✗✕]/g, '');
        expect(colourEmoji.test(stripped), `${code}:${key} = ${value}`).toBe(false);
      }
    });
  }
});

describe('drawing vocabulary (#345)', () => {
  // Every user-facing string says "drawing page" in its language;
  // "canvas" survives only as the technical pad_type/API/MCP
  // identifier, never as a UI word.
  const drawingWord: Record<string, RegExp> = {
    fr: /dessin/i,
    en: /drawing/i,
    de: /zeichen/i,
    es: /dibujo/i,
    'zh-CN': /绘图/,
  };
  const creationKeys = [
    'sidebar.newCanvas', 'dashboard.newCanvas', 'command.newCanvas',
    'command.nameCanvas', 'command.createCanvasNamed',
    'dashboard.typeCanvas', 'command.typeCanvas',
    'templates.galleryCanvas', 'templates.padType_canvas',
    'sidebar.newDrawingHere', 'create.blankDrawing',
  ];

  for (const [code, tree] of Object.entries(locales)) {
    it(`${code} creation surfaces say drawing, never canvas`, () => {
      const flat = flatten(tree as Tree);
      for (const key of creationKeys) {
        expect(flat[key], `${code}:${key}`).toMatch(drawingWord[code] as RegExp);
      }
      for (const [key, value] of Object.entries(flat)) {
        expect(value, `${code}:${key} = ${value}`)
          .not.toMatch(/canvas|画布|leinwand|lienzo|canevas/i);
      }
    });
  }
});

it('keeps the highlights namespace in every locale (#490)', () => {
  for (const tree of Object.values(locales)) {
    expect(Object.keys(tree.highlights)).toEqual(expect.arrayContaining(['title', 'add', 'note', 'search', 'copy', 'remove']));
  }
});
