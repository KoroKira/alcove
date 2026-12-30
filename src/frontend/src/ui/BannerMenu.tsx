import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { apiFetch } from '../api/client';
import { useMenuKeyboard } from '../hooks/useMenuKeyboard';
import { announceBanner, getCardFallback, motifs, paletteNames, palettes, patternFor, setCardFallback, type Banner, type CardFallback } from '../lib/padBanner';
import { PadBanner } from './PadBanner';
import './BannerMenu.scss';

const types = ['image/jpeg', 'image/png', 'image/webp'];
type Change = Pick<Banner, 'motif' | 'palette'> & { shuffle?: boolean };

export function BannerMenu({ id, title, banner, x, y, onChange, onClose }: {
  id: string;
  title: string;
  banner: Banner;
  x: number;
  y: number;
  onChange?: (next: Banner) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const menu = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [fallback, setFallback] = useState<CardFallback>(getCardFallback);
  const [error, setError] = useState('');
  const { motif, palette } = patternFor(id, title, banner);
  useMenuKeyboard(menu, true, onClose);
  useEffect(() => {
    const outside = (e: PointerEvent) => {
      if (!menu.current?.contains(e.target as Node)) onClose();
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [onClose]);

  async function save(change: Change | File | null) {
    if (busy) return;
    if (change instanceof File && (!types.includes(change.type) || change.size > 4 * 1024 * 1024)) {
      setError(t('banner.invalid'));
      return;
    }
    setBusy(true);
    setError('');
    try {
      const path = `/api/pad/${encodeURIComponent(id)}/banner`;
      let response: Response;
      if (change instanceof File) {
        const body = new FormData();
        body.append('file', change);
        response = await apiFetch(path + '/image', { method: 'PUT', body });
      } else {
        response = await apiFetch(path, change
          ? { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode: 'generated', ...change }) }
          : { method: 'DELETE' });
      }
      if (!response.ok) throw new Error(String(response.status));
      const next: Banner = await response.json();
      announceBanner(id, next);
      onChange?.(next);
    } catch {
      setError(t('banner.error'));
    } finally {
      setBusy(false);
    }
  }

  return createPortal(
    <div ref={menu} className="banner-menu" role="menu" aria-label={`${t('banner.edit')} — ${title}`} aria-busy={busy}
      style={{ left: `clamp(8px, ${x}px, 100vw - 304px)`, top: `clamp(8px, ${y}px, 100dvh - 568px)` }}>
      <div className="banner-menu__head">{t('banner.edit')}</div>
      <button type="button" role="menuitem" onClick={() => input.current?.click()}>{t('banner.upload')}</button>
      <button type="button" role="menuitem" onClick={() => save(null)}>{t('banner.auto')}</button>
      <div className="banner-menu__head">{t('banner.fallback')}</div>
      <div className="banner-menu__fallback" role="group" aria-label={t('banner.fallback')}>
        {(['generated', 'text'] as const).map(value => (
          <button key={value} type="button" role="menuitemradio" aria-checked={value === fallback}
            onClick={() => { setFallback(value); setCardFallback(value); }}>
            {t(value === 'text' ? 'banner.fallbackText' : 'banner.fallbackGenerated')}
          </button>
        ))}
      </div>
      <button type="button" role="menuitem" onClick={() => save({ shuffle: true })}>{t('banner.shuffle')}</button>
      <div className="banner-menu__grid" role="group" aria-label={t('banner.motifGroup')}>
        {motifs.map(value => (
          <button key={value} type="button" role="menuitemradio" aria-checked={value === motif}
            aria-label={t(`banner.motifs.${value}`)} title={t(`banner.motifs.${value}`)}
            onClick={() => save({ motif: value })}>
            <PadBanner id={id} title={title} banner={{ kind: 'generated', motif: value, palette, seed_salt: banner.seed_salt ?? '' }} />
          </button>
        ))}
      </div>
      <div className="banner-menu__colors" role="group" aria-label={t('banner.paletteGroup')}>
        {paletteNames.map(value => (
          <button key={value} type="button" role="menuitemradio" aria-checked={value === palette}
            aria-label={t(`banner.palettes.${value}`)} title={t(`banner.palettes.${value}`)}
            onClick={() => save({ palette: value })}>
            <span style={{ background: palettes[value][0], borderColor: palettes[value][1] }} />
          </button>
        ))}
      </div>
      <input hidden ref={input} type="file" accept={types.join(',')} onChange={e => {
        const file = e.target.files?.[0];
        e.target.value = '';
        if (file) void save(file);
      }} />
      {error && <div role="alert">{error}</div>}
    </div>, document.body,
  );
}
