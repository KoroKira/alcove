import React, { useCallback, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X, ChevronDown } from 'lucide-react';
import type { Tab } from '../hooks/usePadTabs';
import DocumentPad from '../pad/DocumentPad';
import { useMenuKeyboard } from '../hooks/useMenuKeyboard';
import './SplitDocPanel.scss';

interface Props {
  tabs: Tab[];
  docTabId: string;
  onChangeDoc: (id: string) => void;
  onClose: () => void;
}

const SplitDocPanel: React.FC<Props> = ({ tabs, docTabId, onChangeDoc, onClose }) => {
  const { t } = useTranslation();
  const [width, setWidth] = useState(400);
  const [pickerOpen, setPickerOpen] = useState(false);
  const pickerRef = useRef<HTMLDivElement>(null);
  useMenuKeyboard(pickerRef, pickerOpen, () => setPickerOpen(false));
  const dragStartX = useRef<number | null>(null);
  const dragStartW = useRef<number>(400);

  const docTabs = tabs.filter(t => t.padType === 'document');
  const currentTab = tabs.find(t => t.id === docTabId);

  const onMouseDown = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    dragStartX.current = e.clientX;
    dragStartW.current = width;
    const onMove = (ev: MouseEvent) => {
      const delta = dragStartX.current! - ev.clientX;
      setWidth(Math.max(280, Math.min(900, dragStartW.current + delta)));
    };
    const onUp = () => {
      dragStartX.current = null;
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  }, [width]);

  return (
    <div className="split-panel" style={{ width }}>
      <div className="split-panel__resize" onMouseDown={onMouseDown} />
      <div className="split-panel__header">
        <button
          className="split-panel__tab-btn"
          onClick={() => setPickerOpen(v => !v)}
          aria-expanded={pickerOpen}
          aria-haspopup="true"
        >
          <span className="split-panel__tab-title">{currentTab?.title || t('split.document')}</span>
          <ChevronDown size={12} />
        </button>
        {pickerOpen && (
          <div ref={pickerRef} className="split-panel__picker" role="menu">
            {docTabs.map(t => (
              <button
                key={t.id}
                role="menuitemradio"
                aria-checked={t.id === docTabId}
                className={`split-panel__picker-item${t.id === docTabId ? ' split-panel__picker-item--active' : ''}`}
                onClick={() => { onChangeDoc(t.id); setPickerOpen(false); }}
              >
                {t.title}
              </button>
            ))}
            {docTabs.length === 0 && (
              <span className="split-panel__picker-empty">{t('split.noDocument')}</span>
            )}
          </div>
        )}
        <button className="split-panel__close" onClick={onClose} aria-label={t('common.close')}>
          <X size={14} aria-hidden="true" />
        </button>
      </div>
      <div className="split-panel__body">
        <DocumentPad
          padId={docTabId}
          theme={currentTab?.theme || 'dark'}
          tabs={tabs}
        />
      </div>
    </div>
  );
};

export default SplitDocPanel;
