import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';

import fr from './locales/fr.json';
import en from './locales/en.json';
import de from './locales/de.json';
import es from './locales/es.json';
import zhCN from './locales/zh-CN.json';

export const LANGUAGES = {
  fr: { label: 'Français', shortCode: 'FR' },
  en: { label: 'English', shortCode: 'EN' },
  de: { label: 'Deutsch', shortCode: 'DE' },
  es: { label: 'Español', shortCode: 'ES' },
  'zh-CN': { label: '中文', shortCode: 'ZH' },
} as const;

export type LangCode = keyof typeof LANGUAGES;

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

i18n
  .use(initReactI18next)
  .init({
    resources: {
      fr: { translation: fr },
      en: { translation: en },
      de: { translation: de },
      es: { translation: es },
      'zh-CN': { translation: zhCN },
    },
    lng: resolveInitialLanguage(readSavedLang()),
    fallbackLng: 'fr',
    interpolation: { escapeValue: false },
  });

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

export const setLanguage = (lang: LangCode) => {
  i18n.changeLanguage(lang);
  try {
    localStorage.setItem('pad-ws-lang', lang);
  } catch {
    // Storage blocked: the choice still applies for this session.
  }
};

export default i18n;
