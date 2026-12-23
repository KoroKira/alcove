import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';

export const LANGUAGES = {
  fr: { label: 'Français', shortCode: 'FR' },
  en: { label: 'English', shortCode: 'EN' },
  de: { label: 'Deutsch', shortCode: 'DE' },
  es: { label: 'Español', shortCode: 'ES' },
  'zh-CN': { label: '中文', shortCode: 'ZH' },
} as const;

export type LangCode = keyof typeof LANGUAGES;

/** BCP-47 tag for third-party surfaces (Excalidraw langCode, speech synthesis). */
export function bcp47(lang: string | undefined): string {
  const map: Record<string, string> = { fr: 'fr-FR', en: 'en-US', de: 'de-DE', es: 'es-ES', zh: 'zh-CN' };
  return map[(lang || 'fr').slice(0, 2)] ?? 'fr-FR';
}

/**
 * Normalize a BCP-47-ish tag ("fr-FR", "zh_TW", "EN") to a supported
 * language, or null when unsupported. Any Chinese variant maps to the
 * single Chinese locale we ship (zh-CN).
 */
export function normalizeLang(raw: string | null | undefined): LangCode | null {
  if (!raw) return null;
  const tag = raw.trim().toLowerCase().replace('_', '-');
  if (tag in LANGUAGES) return tag as LangCode;
  const prefix = tag.split('-')[0] ?? '';
  if (prefix === 'zh') return 'zh-CN';
  return prefix in LANGUAGES ? (prefix as LangCode) : null;
}

/**
 * Default language for a first visit (no saved choice): the browser's
 * preferred languages in order (navigator.languages, i.e. the
 * Accept-Language order), first supported one wins. Fallback is French:
 * Alcove's home instance (codicam) is French, and fr is also the
 * i18next fallbackLng for missing keys.
 */
export function detectLang(
  browserLanguages: readonly string[] =
    typeof navigator !== 'undefined'
      ? navigator.languages?.length
        ? navigator.languages
        : [navigator.language]
      : [],
): LangCode {
  for (const candidate of browserLanguages) {
    const lang = normalizeLang(candidate);
    if (lang) return lang;
  }
  return 'fr';
}

/** A saved choice always wins over browser detection (existing users). */
export function resolveInitialLanguage(
  savedRaw: string | null | undefined,
  browserLanguages?: readonly string[],
): LangCode {
  return normalizeLang(savedRaw) ?? detectLang(browserLanguages);
}

function readSavedLang(): string | null {
  try {
    return localStorage.getItem('pad-ws-lang');
  } catch {
    return null; // storage blocked (private mode / policy): detect instead
  }
}

// Lazy locales (perf lot 2026-12-19): the five locale JSONs are ~110 KB
// raw each and used to be imported statically, so every first load
// shipped ~550 KB raw (~165 KB gzip) of translations to display one
// language. Each locale is now its own chunk, loaded on demand: only
// the initial language blocks the first render (index.tsx awaits
// ensureInitialLanguage), a language switch loads its chunk before
// applying, and the French fallback bundle is fetched in the
// background when the active language is not French (key parity
// across locales is enforced by locales.test.ts, so the fallback is
// only a safety net, never needed for a shipped key).
const LOCALE_LOADERS: Record<LangCode, () => Promise<{ default: Record<string, unknown> }>> = {
  fr: () => import('./locales/fr.json'),
  en: () => import('./locales/en.json'),
  de: () => import('./locales/de.json'),
  es: () => import('./locales/es.json'),
  'zh-CN': () => import('./locales/zh-CN.json'),
};

const loadedLanguages = new Set<LangCode>();
const loadingLanguages = new Map<LangCode, Promise<void>>();

export function loadLanguage(lang: LangCode): Promise<void> {
  if (loadedLanguages.has(lang)) return Promise.resolve();
  const inFlight = loadingLanguages.get(lang);
  if (inFlight) return inFlight;
  const promise = LOCALE_LOADERS[lang]()
    .then((mod) => {
      i18n.addResourceBundle(lang, 'translation', mod.default, true, true);
      loadedLanguages.add(lang);
    })
    .finally(() => {
      loadingLanguages.delete(lang);
    });
  loadingLanguages.set(lang, promise);
  return promise;
}

/** Warm a language chunk (hover/focus on the language picker). */
export function preloadLanguage(lang: LangCode): void {
  void loadLanguage(lang).catch(() => undefined);
}

const initialLanguage = resolveInitialLanguage(readSavedLang());

i18n
  .use(initReactI18next)
  .init({
    resources: {},
    lng: initialLanguage,
    fallbackLng: 'fr',
    interpolation: { escapeValue: false },
  });

let initialLanguagePromise: Promise<void> | null = null;

/**
 * Load the initial language bundle; index.tsx awaits this before the
 * first render so no translation key ever flashes. A failed chunk
 * (stale bundle after a deploy) falls back to French, then to
 * rendering anyway — the stale-bundle recovery reload handles the
 * root cause, and a key-only UI beats a blank page.
 */
export function ensureInitialLanguage(): Promise<void> {
  if (!initialLanguagePromise) {
    initialLanguagePromise = loadLanguage(initialLanguage)
      .catch(() => (initialLanguage === 'fr'
        ? undefined
        : loadLanguage('fr').then(() => i18n.changeLanguage('fr'))))
      .catch(() => undefined)
      .then(() => {
        // French fallback bundle in the background, off the boot path.
        if (initialLanguage !== 'fr' && typeof window !== 'undefined') {
          const warm = () => preloadLanguage('fr');
          if (typeof window.requestIdleCallback === 'function') {
            window.requestIdleCallback(warm, { timeout: 4000 });
          } else {
            window.setTimeout(warm, 2000);
          }
        }
      });
  }
  return initialLanguagePromise;
}

/** Keep <html lang> in sync with the UI language so screen readers pick the right voice. */
export function applyDocumentLang(lang: string | undefined) {
  if (typeof document !== 'undefined' && lang) document.documentElement.lang = lang.startsWith('zh') ? 'zh-CN' : lang.slice(0, 2);
}
applyDocumentLang(i18n.language);
i18n.on('languageChanged', applyDocumentLang);
// Excalidraw rewrites <html lang> itself (fr-FR / en-EN only) after it mounts,
// which would label German or Spanish UI text as English. Restore ours.
if (typeof MutationObserver !== 'undefined' && typeof document !== 'undefined') {
  new MutationObserver(() => {
    const wanted = (i18n.language || '').startsWith('zh') ? 'zh-CN' : (i18n.language || '').slice(0, 2);
    if (wanted && document.documentElement.lang !== wanted) document.documentElement.lang = wanted;
  }).observe(document.documentElement, { attributes: true, attributeFilter: ['lang'] });
}

// Only the latest switch applies: two rapid switches load their chunks
// concurrently and the slower one must not win after the fact.
let languageSwitchGeneration = 0;

export const setLanguage = async (lang: LangCode): Promise<void> => {
  const generation = ++languageSwitchGeneration;
  try {
    localStorage.setItem('pad-ws-lang', lang);
  } catch {
    // Storage blocked: the choice still applies for this session.
  }
  try {
    await loadLanguage(lang);
  } catch {
    // Chunk failed (offline / stale bundle): keep the current language
    // rather than switching to a bundle of raw keys, and un-persist
    // the choice so the next boot does not retry a broken switch.
    if (generation === languageSwitchGeneration) {
      try {
        localStorage.setItem('pad-ws-lang', normalizeLang(i18n.language) ?? 'fr');
      } catch { /* storage blocked */ }
    }
    return;
  }
  if (generation !== languageSwitchGeneration) return;
  await i18n.changeLanguage(lang);
};

export default i18n;
