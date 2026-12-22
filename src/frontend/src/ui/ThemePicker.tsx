import React, { useEffect, useRef, useState } from 'react';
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
  const panelRef = useRef<HTMLDivElement>(null);
  const [customThemes, setCustomThemes] = useState<Theme[]>(loadCustomThemes);
  const [importOpen, setImportOpen] = useState(false);

  const select = (theme: Theme) => { applyTheme(theme); onSelect(theme); };

  // Roving tabindex (issue #33): one card in the Tab order (the active
  // theme, else the first), arrows walk the grids in DOM order across
  // sections, focus only — Enter/Space applies. Export/delete actions
  // are real buttons next to the card button (no interactive element
  // nested inside a button) and join the Tab order only for the
  // roving card: arrow to a card, then Tab reaches its actions.
  const brandThemes = BRAND_THEME_IDS.map(id => THEMES.find(th => th.id === id)).filter((th): th is Theme => Boolean(th));
  const communityThemes = THEMES.filter(th => !isBrandTheme(th));
  const cardIds = [
    ...brandThemes.map(th => th.id),
    ...communityThemes.map(th => th.id),
    ...GALLERY_THEMES.map(th => galleryStoredId(th)),
    ...customThemes.map(th => th.id),
  ];
  const [rovingIndex, setRovingIndex] = useState(() => {
    const active = cardIds.indexOf(currentThemeId);
    return active >= 0 ? active : 0;
  });
  const pendingFocusRef = useRef<number | null>(null);

  const deleteCustom = (id: string, cardIndex?: number) => {
    // If focus was inside the deleted card, land on the next card
    // (previous when it was the last), never on <body>.
    const panel = panelRef.current;
    if (cardIndex !== undefined && panel?.contains(document.activeElement)) {
      pendingFocusRef.current = cardIndex;
    }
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
  useModalKeyboard(panelRef, onClose);

  // After a deletion that held focus, focus the card that took its
  // place (clamped to the new last card).
  useEffect(() => {
    if (pendingFocusRef.current === null) return;
    const cards = panelRef.current?.querySelectorAll<HTMLElement>('.theme-picker__card-main');
    if (!cards || cards.length === 0) { pendingFocusRef.current = null; return; }
    const idx = Math.min(pendingFocusRef.current, cards.length - 1);
    pendingFocusRef.current = null;
    setRovingIndex(idx);
    cards[idx]?.focus();
  }, [customThemes]);

  const focusCard = (index: number) => {
    const cards = panelRef.current?.querySelectorAll<HTMLElement>('.theme-picker__card-main');
    const target = cards?.[index];
    if (!target) return;
    setRovingIndex(index);
    target.focus();
    target.scrollIntoView?.({ block: 'nearest' });
  };

  const onGridKeyDown = (e: React.KeyboardEvent) => {
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(e.key)) return;
    const target = e.target as HTMLElement;
    const card = target.closest('.theme-picker__card');
    if (!card) return; // header / import fields keep native arrows
    const cards = Array.from(panelRef.current?.querySelectorAll<HTMLElement>('.theme-picker__card-main') ?? []);
    const index = cards.findIndex(c => c.closest('.theme-picker__card') === card);
    if (index < 0 || cards.length === 0) return;
    let next = index;
    if (e.key === 'ArrowLeft') next = index - 1;
    else if (e.key === 'ArrowRight') next = index + 1;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = cards.length - 1;
    else {
      // Up/Down: nearest row in real layout geometry, closest column
      // centre — the brand grid has 2 columns, the others 3, and
      // sections stack, so no hard-coded column count. Degenerate
      // geometry (jsdom) falls back to the grid's computed columns.
      const dir = e.key === 'ArrowDown' ? 1 : -1;
      const rects = cards.map(c => c.getBoundingClientRect());
      const cur = rects[index]!;
      const curCx = cur.left + cur.width / 2;
      const candidates = rects
        .map((r, i) => ({ r, i }))
        .filter(({ r }) => dir > 0 ? r.top > cur.top + 4 : r.top < cur.top - 4);
      if (candidates.length > 0 && cur.height > 0) {
        const rowTop = dir > 0
          ? Math.min(...candidates.map(c => c.r.top))
          : Math.max(...candidates.map(c => c.r.top));
        const row = candidates.filter(c => Math.abs(c.r.top - rowTop) <= 8);
        next = row.reduce((best, c) =>
          Math.abs(c.r.left + c.r.width / 2 - curCx) < Math.abs(rects[best]!.left + rects[best]!.width / 2 - curCx) ? c.i : best,
        row[0]!.i);
      } else {
        const grid = card.closest('.theme-picker__grid');
        const template = grid ? getComputedStyle(grid).gridTemplateColumns : '';
        const repeat = /^repeat\((\d+),/.exec(template);
        const cols = repeat
          ? Number(repeat[1])
          : template.split(' ').filter(tok => /^-?[\d.]+(px|fr|%)$/.test(tok)).length;
        next = index + dir * (cols > 0 ? cols : grid?.classList.contains('theme-picker__grid--brand') ? 2 : 3);
      }
    }
    e.preventDefault();
    if (next !== index && next >= 0 && next < cards.length) focusCard(next);
  };

  // Card props in DOM order across sections (roving tabindex).
  let cardCursor = 0;
  const cardProps = () => {
    const index = cardCursor++;
    return {
      cardIndex: index,
      tabbable: index === rovingIndex,
      onCardFocus: () => setRovingIndex(index),
    };
  };

  return (
    <div className="theme-picker__backdrop" onClick={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="theme-picker" ref={panelRef} role="dialog" aria-modal="true" aria-label={t('sidebar.theme')} onKeyDown={onGridKeyDown}>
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
            {brandThemes.map(theme => <ThemeCard key={theme.id} theme={theme} active={theme.id === currentThemeId} onSelect={select} brand {...cardProps()} />)}
          </div>

          <p className="theme-picker__section-label">{t('themePicker.communityPresets')}</p>
          <div className="theme-picker__grid">
            {communityThemes.map(theme => <ThemeCard key={theme.id} theme={theme} active={theme.id === currentThemeId} onSelect={select} {...cardProps()} />)}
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
                {...cardProps()}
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
                    {...cardProps()}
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
  theme, active, onSelect, onDelete, custom, brand, gallery, cardIndex, tabbable, onCardFocus,
}: {
  theme: Theme; active: boolean;
  onSelect: (t: Theme) => void;
  onDelete?: (id: string, cardIndex?: number) => void;
  custom?: boolean;
  brand?: boolean;
  gallery?: boolean;
  cardIndex: number;
  tabbable: boolean;
  onCardFocus: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className={`theme-picker__card${active ? ' theme-picker__card--active' : ''}`}>
      <button
        type="button"
        className="theme-picker__card-main"
        tabIndex={tabbable ? 0 : -1}
        aria-current={active || undefined}
        onClick={() => onSelect(theme)}
        onFocus={onCardFocus}
        title={theme.author ? `${theme.name} — ${t('themePicker.byAuthor', { author: theme.author })}` : theme.name}
      >
        <div className="theme-picker__preview">
          <ThemeMiniPreview theme={theme} />
          {active && <div className="theme-picker__check"><Check size={12} /></div>}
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
      {(custom || gallery) && (
        <span className="theme-picker__card-actions">
          <button
            type="button"
            className="theme-picker__action"
            tabIndex={tabbable ? 0 : -1}
            aria-label={t('themePicker.export')}
            title={t('themePicker.export')}
            onFocus={onCardFocus}
            onClick={() => downloadTheme(theme)}
          >
            <Download size={12} />
          </button>
          {onDelete && (
            <button
              type="button"
              className="theme-picker__action theme-picker__action--delete"
              tabIndex={tabbable ? 0 : -1}
              aria-label={t('themePicker.deletePreset')}
              title={t('themePicker.deletePreset')}
              onFocus={onCardFocus}
              onClick={() => onDelete(theme.id, cardIndex)}
            >
              <Trash2 size={12} />
            </button>
          )}
        </span>
      )}
    </div>
  );
}
