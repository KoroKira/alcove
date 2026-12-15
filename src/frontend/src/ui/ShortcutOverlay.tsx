import React, { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import { SHORTCUTS, SHORTCUT_GROUPS, displayShortcutKey } from '../constants/shortcuts';
import { Input } from './primitives';
import './ShortcutOverlay.scss';

interface Props {
  onClose: () => void;
}

/** In-app shortcut reference (Cmd+/), rendered from the same registry
 *  that drives the global bindings — see constants/shortcuts.ts. */
export default function ShortcutOverlay({ onClose }: Props) {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  useEffect(() => {
    const handler = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    document.addEventListener('keydown', handler, true); // capture: Excalidraw swallows Escape otherwise
    return () => document.removeEventListener('keydown', handler, true);
  }, [onClose]);

  const platform = typeof navigator !== 'undefined' ? navigator.platform : '';
  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    return SHORTCUT_GROUPS.map(group => ({
      group,
      items: SHORTCUTS.filter(s => s.group === group).filter(s =>
        !q || t(s.descKey).toLowerCase().includes(q)
          || s.keys.map(k => displayShortcutKey(k, platform)).join('+').toLowerCase().includes(q)),
    })).filter(g => g.items.length > 0);
  }, [query, t, platform]);

  return (
    <div className="shortcut__backdrop" onClick={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="shortcut__panel" role="dialog" aria-modal="true" aria-label={t('shortcuts.title')}>
        <div className="shortcut__header">
          <span className="shortcut__title">{t('shortcuts.title')}</span>
          <button className="shortcut__close" onClick={onClose} aria-label={t('shortcuts.close')}><X size={14} /></button>
        </div>
        <div className="shortcut__search">
          <Input
            autoFocus
            value={query}
            onChange={e => setQuery(e.target.value)}
            placeholder={t('shortcuts.searchPlaceholder')}
            aria-label={t('shortcuts.searchPlaceholder')}
          />
        </div>
        <div className="shortcut__body">
          {groups.map(({ group, items }) => (
            <div key={group} className="shortcut__group">
              <div className="shortcut__group-label">{t(`shortcuts.group_${group}`)}</div>
              {items.map(item => (
                <div key={item.id} className="shortcut__item">
                  <span className="shortcut__desc">{t(item.descKey)}</span>
                  <span className="shortcut__keys">
                    {item.keys.map((k, j) => (
                      <React.Fragment key={j}>
                        <kbd className="shortcut__key">{displayShortcutKey(k, platform)}</kbd>
                        {j < item.keys.length - 1 && <span className="shortcut__plus">+</span>}
                      </React.Fragment>
                    ))}
                  </span>
                </div>
              ))}
            </div>
          ))}
          {groups.length === 0 && <p className="shortcut__empty">{t('shortcuts.noResults')}</p>}
        </div>
        <div className="shortcut__footer">
          <kbd className="shortcut__key">Esc</kbd> {t('shortcuts.toClose')}
        </div>
      </div>
    </div>
  );
}
