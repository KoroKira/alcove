import React, { useEffect, useMemo, useRef, useState } from 'react';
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
  const panelRef = useRef<HTMLDivElement>(null);
  // Captured during the first render: the search Input's autoFocus
  // fires before effects, so an effect would capture the search field
  // itself as the "opener" and restore focus to a detached node.
  const [previouslyFocused] = useState(() =>
    document.activeElement instanceof HTMLElement ? document.activeElement : null);
  // aria-modal promises a trap: Tab used to walk out of the panel into
  // the page behind it, and closing dropped focus on <body>. Trap Tab
  // inside, restore focus to the opener, and keep Escape from also
  // closing the view behind (dashboard).
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        onClose();
        return;
      }
      if (e.key !== 'Tab' || !panelRef.current) return;
      const focusable = Array.from(panelRef.current.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])'));
      if (focusable.length === 0) { e.preventDefault(); return; }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (e.shiftKey && (active === first || !panelRef.current.contains(active))) {
        e.preventDefault();
        last?.focus();
      } else if (!e.shiftKey && (active === last || !panelRef.current.contains(active))) {
        e.preventDefault();
        first?.focus();
      }
    };
    document.addEventListener('keydown', handler, true); // capture: Excalidraw swallows Escape otherwise
    return () => {
      document.removeEventListener('keydown', handler, true);
      if (previouslyFocused?.isConnected) previouslyFocused.focus();
    };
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
      <div ref={panelRef} className="shortcut__panel" role="dialog" aria-modal="true" aria-label={t('shortcuts.title')}>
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
