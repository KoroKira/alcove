import React, { useRef, useState } from 'react';
import { useModalKeyboard } from '../hooks/useModalKeyboard';
import { X, Check, Plus, Trash2, Download, RotateCcw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { BRAND_THEME_IDS, THEMES, applyTheme, getTheme, isBrandTheme, type Theme } from '../themes';
import { downloadTheme, loadCustomThemes, saveCustomThemes } from '../themes/community';
import { GALLERY_THEMES, galleryStoredId } from '../themes/gallery';
import { Badge, Button, IconButton } from './primitives';
import ThemeImportPanel from './ThemeImportPanel';
import ThemeMiniPreview from './ThemeMiniPreview';
import './ThemeMiniPreview.scss';
import './ThemePicker.scss';

interface Props {
  currentThemeId: string;
  onClose: () => void;
  onSelect: (theme: Theme) => void;
  onOpenBuilder: () => void;
}

/**
 * Theme gallery (issue #36): Alcove brand themes first, then community
 * presets, then locally stored themes (builder + imported files). Every
 * card previews a matte miniature of the real interface in that theme.
 */
export default function ThemePicker({ currentThemeId, onClose, onSelect, onOpenBuilder }: Props) {
  const { t } = useTranslation();
  const [customThemes, setCustomThemes] = useState<Theme[]>(loadCustomThemes);
  const [importOpen, setImportOpen] = useState(false);

  const select = (theme: Theme) => { applyTheme(theme); onSelect(theme); };

  const deleteCustom = (id: string) => {
    const next = customThemes.filter(th => th.id !== id);
    setCustomThemes(next);
    saveCustomThemes(next);
    if (id === currentThemeId) {
      // Deleting the active theme falls back to the brand theme, never
      // to a half-applied palette.
      const wasDark = customThemes.find(th => th.id === id)?.dark ?? false;
      select(getTheme(wasDark ? 'pad-dark' : 'pad-light'));
    }
  };

  const applyGallery = (theme: Theme) => {
    // Applying a gallery theme stores it locally under a stable id,
    // exactly like importing its file: it then lives in "My themes",
    // can be re-exported or deleted, and survives reloads.
    const stored: Theme = { ...theme, id: galleryStoredId(theme), source: 'imported' };
    const next = [stored, ...customThemes.filter(th => th.id !== stored.id)];
    setCustomThemes(next);
    saveCustomThemes(next);
    select(stored);
  };

  const onImported = (theme: Theme) => {
    setCustomThemes(loadCustomThemes());
    setImportOpen(false);
    onSelect(theme);
  };

  const currentIsBrand = (BRAND_THEME_IDS as readonly string[]).includes(currentThemeId);
  const resetToBrand = () => {
    const current = [...THEMES, ...customThemes].find(th => th.id === currentThemeId);
    select(getTheme(current?.dark ? 'pad-dark' : 'pad-light'));
  };

  // Contrat modal partagé : Échap ferme cette surface seule (pas la
  // vue derrière), Tab piégé, focus restauré à l'ouvreur.
  const panelRef = useRef<HTMLDivElement>(null);
  useModalKeyboard(panelRef, onClose);

  const brandThemes = BRAND_THEME_IDS.map(id => THEMES.find(th => th.id === id)).filter((th): th is Theme => Boolean(th));
  const communityThemes = THEMES.filter(th => !isBrandTheme(th));

  return (
    <div className="theme-picker__backdrop" onClick={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="theme-picker" ref={panelRef} role="dialog" aria-modal="true" aria-label={t('sidebar.theme')}>
        <div className="theme-picker__header">
          <span className="theme-picker__title">{t('sidebar.theme')}</span>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
            {!currentIsBrand && (
              <Button variant="ghost" size="sm" onClick={resetToBrand}>
                <RotateCcw size={14} /> {t('themePicker.resetBrand')}
              </Button>
            )}
            <Button variant="ghost" size="sm" onClick={() => setImportOpen(o => !o)}>
              {t('themePicker.import')}
            </Button>
            <Button variant="ghost" size="sm" onClick={onOpenBuilder}>
              <Plus size={14} /> {t('themePicker.create')}
            </Button>
            <IconButton label={t('themePicker.close')} size="sm" onClick={onClose}><X size={16} /></IconButton>
          </div>
        </div>

        <div className="theme-picker__scroll">
          {importOpen && (
            <div className="theme-picker__import">
              <ThemeImportPanel onImported={onImported} />
            </div>
          )}

          <p className="theme-picker__section-label">Alcove</p>
          <div className="theme-picker__grid theme-picker__grid--brand">
            {brandThemes.map(theme => <ThemeCard key={theme.id} theme={theme} active={theme.id === currentThemeId} onSelect={select} brand />)}
          </div>

          <p className="theme-picker__section-label">{t('themePicker.communityPresets')}</p>
          <div className="theme-picker__grid">
            {communityThemes.map(theme => <ThemeCard key={theme.id} theme={theme} active={theme.id === currentThemeId} onSelect={select} />)}
          </div>

          <p className="theme-picker__section-label">{t('themePicker.gallery')}</p>
          <div className="theme-picker__grid">
            {GALLERY_THEMES.map(theme => (
              <ThemeCard
                key={theme.id}
                theme={theme}
                active={galleryStoredId(theme) === currentThemeId}
                onSelect={applyGallery}
                gallery
              />
            ))}
          </div>
          <p className="theme-picker__gallery-hint">{t('themePicker.galleryHint')}</p>

          {customThemes.length > 0 && (
            <>
              <p className="theme-picker__section-label theme-picker__section-label--custom">{t('themePicker.myThemes')}</p>
              <div className="theme-picker__grid">
                {customThemes.map(theme => (
                  <ThemeCard
                    key={theme.id}
                    theme={theme}
                    active={theme.id === currentThemeId}
                    onSelect={select}
                    onDelete={deleteCustom}
                    custom
                  />
                ))}
              </div>
            </>
          )}

          <p className="theme-picker__hint">
            {t('themePicker.hint')}
          </p>
        </div>
      </div>
    </div>
  );
}

function ThemeCard({
  theme, active, onSelect, onDelete, custom, brand, gallery,
}: {
  theme: Theme; active: boolean;
  onSelect: (t: Theme) => void;
  onDelete?: (id: string) => void;
  custom?: boolean;
  brand?: boolean;
  gallery?: boolean;
}) {
  const { t } = useTranslation();
  const stop = (e: React.SyntheticEvent) => { e.preventDefault(); e.stopPropagation(); };
  return (
    <button
      className={`theme-picker__card${active ? ' theme-picker__card--active' : ''}`}
      onClick={() => onSelect(theme)}
      title={theme.author ? `${theme.name} — ${t('themePicker.byAuthor', { author: theme.author })}` : theme.name}
    >
      <div className="theme-picker__preview">
        <ThemeMiniPreview theme={theme} />
        {active && <div className="theme-picker__check"><Check size={12} /></div>}
        {(custom || gallery) && (
          <span className="theme-picker__card-actions">
            <span
              className="theme-picker__action"
              role="button"
              tabIndex={0}
              aria-label={t('themePicker.export')}
              title={t('themePicker.export')}
              onClick={e => { stop(e); downloadTheme(theme); }}
              onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { stop(e); downloadTheme(theme); } }}
            >
              <Download size={12} />
            </span>
            {onDelete && (
              <span
                className="theme-picker__action theme-picker__action--delete"
                role="button"
                tabIndex={0}
                aria-label={t('themePicker.deletePreset')}
                title={t('themePicker.deletePreset')}
                onClick={e => { stop(e); onDelete(theme.id); }}
                onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { stop(e); onDelete(theme.id); } }}
              >
                <Trash2 size={12} />
              </span>
            )}
          </span>
        )}
      </div>

      <div className="theme-picker__card-footer">
        <span className="theme-picker__card-name">{theme.name}</span>
        {brand
          ? <Badge tone="accent">{t('themePicker.defaultBadge')}</Badge>
          : gallery
            ? !theme.dark && <Badge>{t('themePicker.lightBadge')}</Badge>
            : theme.source === 'imported'
              ? <Badge>{t('themePicker.importedBadge')}</Badge>
              : !theme.dark && <Badge>{t('themePicker.lightBadge')}</Badge>}
      </div>
      {theme.author && (
        <div className="theme-picker__card-author">
          {t('themePicker.byAuthor', { author: theme.author })}
        </div>
      )}
      {gallery && theme.description && (
        <div className="theme-picker__card-desc">{theme.description}</div>
      )}
    </button>
  );
}
