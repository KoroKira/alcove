import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';

import fr from './locales/fr.json';
import en from './locales/en.json';
import de from './locales/de.json';
import es from './locales/es.json';
import zhCN from './locales/zh-CN.json';

export const LANGUAGES = {
  fr: { label: 'Français', flag: '🇫🇷' },
  en: { label: 'English', flag: '🇬🇧' },
  de: { label: 'Deutsch', flag: '🇩🇪' },
  es: { label: 'Español', flag: '🇪🇸' },
  'zh-CN': { label: '中文', flag: '🇨🇳' },
} as const;

export type LangCode = keyof typeof LANGUAGES;

function detectLang(): LangCode {
  const nav = navigator.language;
  if (nav in LANGUAGES) return nav as LangCode;
  const prefix = nav.slice(0, 2);
  if (prefix === 'zh') return 'zh-CN';
  return (prefix in LANGUAGES ? prefix : 'fr') as LangCode;
}

const savedRaw = localStorage.getItem('pad-ws-lang');
const saved = (savedRaw && savedRaw in LANGUAGES ? savedRaw : null) as LangCode | null;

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
    lng: saved ?? detectLang(),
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
  localStorage.setItem('pad-ws-lang', lang);
};

export default i18n;
