import { describe, expect, it } from 'vitest';
import i18n, { ensureInitialLanguage, loadLanguage, setLanguage } from './index';

// Lazy locales (perf lot 2026-12-19): locale JSONs are per-language
// chunks, not static imports. The initial language must be loaded
// before first render, and a switch must load its bundle before
// applying so the UI never shows raw keys.
describe('lazy locales', () => {
  it('loads the initial language bundle on demand', async () => {
    await ensureInitialLanguage();
    expect(i18n.t('common.close')).not.toBe('common.close');
  });

  it('setLanguage loads the bundle before switching', async () => {
    await setLanguage('de');
    expect(i18n.language).toBe('de');
    expect(i18n.t('common.close')).toBe('Schließen');
    await setLanguage('fr');
    expect(i18n.language).toBe('fr');
    expect(i18n.t('common.close')).toBe('Fermer');
  });

  it('loadLanguage is idempotent', async () => {
    await loadLanguage('es');
    await loadLanguage('es');
    expect(i18n.getResourceBundle('es', 'translation')).toBeTruthy();
  });

  it('rapid switches apply only the latest one', async () => {
    const first = setLanguage('de');
    const second = setLanguage('en');
    await Promise.all([first, second]);
    expect(i18n.language).toBe('en');
    await setLanguage('fr');
  });
});
