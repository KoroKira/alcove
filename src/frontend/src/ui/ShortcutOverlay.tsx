import React, { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import groups from './shortcutReference.json';
import './ShortcutOverlay.scss';

interface Props {
  onClose: () => void;
}

export default function ShortcutOverlay({ onClose }: Props) {
  const { i18n, t } = useTranslation();
  const french = i18n.resolvedLanguage?.startsWith('fr');
  const title = t('command.keyboardShortcuts');
  const modifier = /^(Mac|iPhone|iPad)/.test(navigator.platform) ? '⌘' : 'Ctrl';
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const previous = document.activeElement;
    closeRef.current?.focus();
    return () => {
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
    };
  }, []);

  return (
    <div className="shortcut__backdrop" onClick={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="shortcut__panel" role="dialog" aria-label={title} aria-modal="true"
        onKeyDown={e => {
          if (e.key === 'Tab') e.preventDefault();
          if (e.key === 'Escape') {
            e.stopPropagation();
            onClose();
          }
        }}
      >
        <div className="shortcut__header">
          <span className="shortcut__title">{title}</span>
          <button ref={closeRef} className="shortcut__close" type="button"
            aria-label={french ? 'Fermer' : 'Close'} onClick={onClose}><X size={14} /></button>
        </div>
        <div className="shortcut__body">
          {groups.map(group => (
            <div key={group.title} className="shortcut__group">
              <div className="shortcut__group-label">{french ? group.titleFr : group.title}</div>
              {group.shortcuts.map(shortcut => (
                <div key={shortcut.action} className="shortcut__item">
                  <span className="shortcut__desc">{french ? shortcut.actionFr : shortcut.action}</span>
                  <span className="shortcut__keys">
                    {shortcut.keys.map((key, i) => (
                      <React.Fragment key={key}>
                        <kbd className="shortcut__key">{key === 'Mod' ? modifier : key}</kbd>
                        {i < shortcut.keys.length - 1 && <span className="shortcut__plus">+</span>}
                      </React.Fragment>
                    ))}
                  </span>
                </div>
              ))}
            </div>
          ))}
        </div>
        <div className="shortcut__footer">
          <kbd className="shortcut__key">Esc</kbd> {french ? 'pour fermer' : 'to close'}
        </div>
      </div>
    </div>
  );
}
