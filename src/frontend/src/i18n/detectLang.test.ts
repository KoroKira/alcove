import { describe, expect, it } from 'vitest';
import { detectLang, normalizeLang, resolveInitialLanguage } from './index';

describe('default language detection', () => {
  it('follows the browser language', () => {
    expect(detectLang(['fr-FR', 'en-US'])).toBe('fr');
    expect(detectLang(['en-US', 'fr-FR'])).toBe('en');
    expect(detectLang(['de-DE'])).toBe('de');
    expect(detectLang(['es-419'])).toBe('es');
  });

  it('skips unsupported preferences to the next supported one', () => {
    expect(detectLang(['it-IT', 'de-DE', 'en'])).toBe('de');
  });

  it('falls back to French when nothing supported is preferred', () => {
    expect(detectLang(['it-IT', 'pt-BR'])).toBe('fr');
    expect(detectLang([])).toBe('fr');
  });

  it('maps any Chinese variant to zh-CN and normalizes case/underscores', () => {
    expect(detectLang(['zh-TW'])).toBe('zh-CN');
    expect(normalizeLang('FR_fr')).toBe('fr');
    expect(normalizeLang('zh-CN')).toBe('zh-CN');
    expect(normalizeLang('xx')).toBeNull();
    expect(normalizeLang(null)).toBeNull();
  });

  it('keeps a saved language over browser detection', () => {
    expect(resolveInitialLanguage('es', ['fr-FR'])).toBe('es');
    expect(resolveInitialLanguage('fr-FR', ['en-US'])).toBe('fr');
  });

  it('ignores an invalid saved value and detects from the browser', () => {
    expect(resolveInitialLanguage('xx', ['de-DE'])).toBe('de');
    expect(resolveInitialLanguage(null, ['fr-CA'])).toBe('fr');
  });
});
