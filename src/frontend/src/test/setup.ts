// Global test setup — runs once before every test file.

import '@testing-library/jest-dom/vitest';
import { afterEach, beforeEach, vi } from 'vitest';
import { cleanup, configure } from '@testing-library/react';
import { ensureInitialLanguage } from '../i18n';

// Lazy locales: production awaits the initial bundle before first
// render (index.tsx); tests that call i18n.t directly need the same
// guarantee, or they assert on raw keys.
await ensureInitialLanguage();

// findBy/waitFor default to 1s, which flakes on the loaded single CI
// runner (ObsidianImport summary, axe document pad, ShareDialog focus
// all timed out on 2026-12-22 evening while passing in isolation).
// Assertions still fail if the UI never settles; they just get a
// realistic budget under load.
configure({ asyncUtilTimeout: 5000 });

// Node versions with an experimental global localStorage can shadow JSDOM's
// storage globals. Provide deterministic per-test storage in either runtime.
function createMemoryStorage(): Storage {
  const values = new Map<string, string>();
  return {
    get length() { return values.size; },
    clear: () => values.clear(),
    getItem: key => values.get(String(key)) ?? null,
    key: index => Array.from(values.keys())[index] ?? null,
    removeItem: key => { values.delete(String(key)); },
    setItem: (key, value) => { values.set(String(key), String(value)); },
  };
}

for (const key of ['localStorage', 'sessionStorage'] as const) {
  if (!window[key]) {
    Object.defineProperty(window, key, { configurable: true, value: createMemoryStorage() });
  }
  vi.stubGlobal(key, window[key]);
}

// Mock react-i18next globally: components import `useTranslation` widely and
// the real i18next isn't initialized here. Return the key back as the
// translation so assertions can still match on stable text, and hand back a
// fake `i18n` object with a known language. Interpolation options are
// appended (`key:value:...`) so accessible names carry the real titles,
// like i18next would render them. This must live in the global mock, not in
// a single suite: with `isolate: false` a component module is cached with
// whichever mock was active when another suite first imported it, so a
// per-file interpolating mock silently stops applying depending on worker
// scheduling (KanbanPad a11y suite, CI run 71289).
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: string | Record<string, unknown>) => {
      if (typeof options === 'string') return options;
      if (!options) return key;
      const { defaultValue, ...values } = options;
      const interpolated = Object.values(values);
      if (interpolated.length > 0) return `${key}:${interpolated.join(':')}`;
      return typeof defaultValue === 'string' ? defaultValue : key;
    },
    i18n: { language: 'fr', changeLanguage: async () => {} },
  }),
  Trans: ({ children }: { children?: unknown }) => children as never,
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

// Unmount + reset DOM between tests so state doesn't leak across suites.
afterEach(() => {
  cleanup();
  localStorage.clear();
  sessionStorage.clear();
});

// Silence i18next's "no init" console.warn in components that import it.
beforeEach(() => {
  vi.spyOn(console, 'warn').mockImplementation(() => {});
});

// Polyfills for jsdom: scrollIntoView is called by AI panel / flashcards but
// doesn't exist in the default jsdom Element prototype.
if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => {};
}
