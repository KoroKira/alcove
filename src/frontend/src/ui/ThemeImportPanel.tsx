import React, { useRef, useState } from 'react';
import { Upload } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { applyTheme, getTheme, type Theme } from '../themes';
import {
  MAX_THEME_FILE_BYTES, checkThemeContrast, loadCustomThemes,
  materializeCommunityTheme, parseCommunityThemeFile, saveCustomThemes,
  type ThemeToken, type ThemeValidationError,
} from '../themes/community';
import { Button } from './primitives';
import ThemeMiniPreview from './ThemeMiniPreview';
import './ThemeMiniPreview.scss';
import './ThemeImportPanel.scss';

const ERROR_KEYS: Record<ThemeValidationError['code'], string> = {
  'too-large': 'themePicker.errors.tooLarge',
  'invalid-json': 'themePicker.errors.invalidJson',
  'not-an-object': 'themePicker.errors.notObject',
  'unknown-key': 'themePicker.errors.unknownKey',
  'bad-format': 'themePicker.errors.badFormat',
  'unsupported-version': 'themePicker.errors.unsupportedVersion',
  'bad-name': 'themePicker.errors.badName',
  'bad-author': 'themePicker.errors.badAuthor',
  'bad-description': 'themePicker.errors.badDescription',
  'bad-dark': 'themePicker.errors.badDark',
  'bad-tokens': 'themePicker.errors.badTokens',
  'unknown-token': 'themePicker.errors.unknownToken',
  'bad-token-value': 'themePicker.errors.badTokenValue',
  'missing-token': 'themePicker.errors.missingToken',
  'low-contrast': 'themePicker.errors.lowContrast',
};

/**
 * Import a community theme file (issue #36). The file is validated
 * strictly, shown as a miniature preview first, and only applied (and
 * stored locally) when the user confirms. A rejected file changes
 * nothing: the current theme stays exactly as it was.
 */
export default function ThemeImportPanel({ onImported }: { onImported: (theme: Theme) => void }) {
  const { t } = useTranslation();
  const inputRef = useRef<HTMLInputElement>(null);
  const [errors, setErrors] = useState<ThemeValidationError[]>([]);
  const [pending, setPending] = useState<Theme | null>(null);

  const onFile = async (file: File | undefined) => {
    if (!file) return;
    setPending(null);
    if (file.size > MAX_THEME_FILE_BYTES) {
      setErrors([{ code: 'too-large' }]);
      return;
    }
    const result = parseCommunityThemeFile(await file.text());
    if (!result.ok) {
      setErrors(result.errors);
      return;
    }
    const materialized = materializeCommunityTheme(
      result.theme,
      getTheme(result.theme.dark ? 'pad-dark' : 'pad-light'),
    );
    // Tokens the file omits inherit the brand base: re-check contrast on
    // the full palette so an inherited text colour on a custom surface
    // cannot slip below the minimums either.
    const contrastErrors = checkThemeContrast(
      materialized.vars as Partial<Record<ThemeToken, string>>,
    );
    if (contrastErrors.length > 0) {
      setErrors(contrastErrors);
      return;
    }
    setErrors([]);
    setPending(materialized);
  };

  const applyPending = () => {
    if (!pending) return;
    const existing = loadCustomThemes().filter(th => th.name !== pending.name);
    saveCustomThemes([...existing, pending]);
    applyTheme(pending);
    setPending(null);
    onImported(pending);
  };

  return (
    <div className="theme-import">
      <input
        ref={inputRef}
        type="file"
        accept=".json,application/json"
        hidden
        aria-label={t('themePicker.import')}
        onChange={e => { void onFile(e.target.files?.[0]); e.target.value = ''; }}
      />
      <div className="theme-import__row">
        <Button variant="ghost" size="sm" onClick={() => inputRef.current?.click()}>
          <Upload size={14} /> {t('themePicker.import')}
        </Button>
        <p className="theme-import__hint">{t('themePicker.importHint')}</p>
      </div>

      {errors.length > 0 && (
        <ul className="theme-import__errors" role="alert">
          {errors.map((e, i) => (
            <li key={i}>{t(ERROR_KEYS[e.code], { detail: e.detail ?? '' })}</li>
          ))}
        </ul>
      )}

      {pending && (
        <div className="theme-import__preview">
          <p className="theme-import__preview-label">{t('themePicker.importPreview')}</p>
          <div className="theme-import__preview-frame">
            <ThemeMiniPreview theme={pending} />
          </div>
          <p className="theme-import__preview-name">
            {pending.name}
            {pending.author && (
              <span className="theme-import__preview-author">
                {' '}{t('themePicker.byAuthor', { author: pending.author })}
              </span>
            )}
          </p>
          {pending.description && (
            <p className="theme-import__preview-desc">{pending.description}</p>
          )}
          <div className="theme-import__preview-actions">
            <Button variant="ghost" size="sm" onClick={() => setPending(null)}>
              {t('themePicker.importCancel')}
            </Button>
            <Button size="sm" onClick={applyPending}>
              {t('themePicker.importApply')}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
