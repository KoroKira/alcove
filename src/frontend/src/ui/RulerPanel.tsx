import React, { useState, useEffect, useCallback, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import type { ExcalidrawImperativeAPI, AppState } from '@atyrode/excalidraw/types';
import type { ExcalidrawElement } from '@atyrode/excalidraw/element/types';
import './RulerPanel.scss';

const DEFAULT_PX_PER_CM = 37.795275591; // 96 DPI standard

interface Bounds {
  x: number; y: number; w: number; h: number;
}

const getBounds = (elements: readonly ExcalidrawElement[]): Bounds | null => {
  // Single pass, no intermediate arrays and no Math.min(...spread)
  // (spread over a huge selection can overflow the call stack).
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  let seen = false;
  for (const e of elements) {
    if (e.isDeleted) continue;
    seen = true;
    if (e.x < minX) minX = e.x;
    if (e.y < minY) minY = e.y;
    const right = e.x + (e.width ?? 0);
    const bottom = e.y + (e.height ?? 0);
    if (right > maxX) maxX = right;
    if (bottom > maxY) maxY = bottom;
  }
  if (!seen) return null;
  return { x: minX, y: minY, w: maxX - minX, h: maxY - minY };
};

const px2cm = (px: number, pxPerCm: number) => (px / pxPerCm).toFixed(2);
const cm2px = (cm: number, pxPerCm: number) => cm * pxPerCm;

interface Props {
  excalidrawAPI: ExcalidrawImperativeAPI;
}

const RulerPanel: React.FC<Props> = ({ excalidrawAPI }) => {
  const { t } = useTranslation();
  const [pxPerCm, setPxPerCm] = useState(DEFAULT_PX_PER_CM);
  const [bounds, setBounds] = useState<Bounds | null>(null);
  const [wInput, setWInput] = useState('');
  const [hInput, setHInput] = useState('');
  const [editingDpi, setEditingDpi] = useState(false);
  const [dpiInput, setDpiInput] = useState('');
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const lastAppState = useRef<AppState | null>(null);

  // Issue #55: refresh runs on every Excalidraw onChange (pan/zoom/drag
  // frames included). Bail out without setState when the selection and
  // its bounds are unchanged, so a 5k+ pad does not re-render this panel
  // per frame; Set lookup keeps the selection scan linear.
  const lastRefreshKey = useRef<string | null>(null);
  const refresh = useCallback((elements: readonly ExcalidrawElement[], appState: AppState) => {
    const ids = Object.keys(appState.selectedElementIds ?? {});
    if (!ids.length) {
      if (lastRefreshKey.current !== '') {
        lastRefreshKey.current = '';
        setSelectedIds([]);
        setBounds(null);
      }
      return;
    }
    const idSet = new Set(ids);
    const sel = elements.filter(e => idSet.has(e.id) && !e.isDeleted);
    const b = getBounds(sel);
    const key = `${ids.join(',')}|${b ? `${b.x},${b.y},${b.w},${b.h}` : 'null'}|${pxPerCm}`;
    if (lastRefreshKey.current === key) return;
    lastRefreshKey.current = key;
    setSelectedIds(ids);
    setBounds(b);
    if (b) {
      setWInput(px2cm(b.w, pxPerCm));
      setHInput(px2cm(b.h, pxPerCm));
    }
    lastAppState.current = appState;
  }, [pxPerCm]);

  useEffect(() => {
    const unsub = excalidrawAPI.onChange((elements, appState) => {
      refresh(elements, appState);
    });
    return () => unsub();
  }, [excalidrawAPI, refresh]);

  if (!bounds || !selectedIds.length) return null;

  const applySize = (newWcm: string, newHcm: string) => {
    const wCm = parseFloat(newWcm);
    const hCm = parseFloat(newHcm);
    if (isNaN(wCm) || isNaN(hCm) || wCm <= 0 || hCm <= 0) return;
    const elements = excalidrawAPI.getSceneElementsIncludingDeleted();
    const selectedSet = new Set(selectedIds);
    const sel = elements.filter(e => selectedSet.has(e.id) && !e.isDeleted);
    if (!sel.length || !bounds) return;

    const scaleW = cm2px(wCm, pxPerCm) / bounds.w;
    const scaleH = cm2px(hCm, pxPerCm) / bounds.h;

    const updated = elements.map(el => {
      if (!selectedSet.has(el.id) || el.isDeleted) return el;
      const dx = el.x - bounds.x;
      const dy = el.y - bounds.y;
      return {
        ...el,
        x: bounds.x + dx * scaleW,
        y: bounds.y + dy * scaleH,
        width: (el.width ?? 0) * scaleW,
        height: (el.height ?? 0) * scaleH,
        version: (el.version ?? 0) + 1,
        versionNonce: Math.floor(Math.random() * 1e9),
        updated: Date.now(),
      };
    });
    excalidrawAPI.updateScene({ elements: updated });
  };

  const handleDpiApply = () => {
    const v = parseFloat(dpiInput);
    if (!isNaN(v) && v > 0) setPxPerCm(v / 2.54);
    setEditingDpi(false);
  };

  const dpi = Math.round(pxPerCm * 2.54);

  return (
    <div className="ruler-panel">
      <div className="ruler-panel__title">
        {t('ruler.title')}
        <button
          className="ruler-panel__dpi-btn"
          title={t('ruler.resolution', { dpi })}
          onClick={() => { setEditingDpi(v => !v); setDpiInput(String(dpi)); }}
        >
          {dpi} DPI
        </button>
      </div>
      {editingDpi && (
        <div className="ruler-panel__row">
          <input
            className="ruler-panel__input"
            value={dpiInput}
            onChange={e => setDpiInput(e.target.value)}
            onKeyDown={e => e.key === 'Enter' && handleDpiApply()}
            placeholder="DPI"
            autoFocus
          />
          <button className="ruler-panel__apply" onClick={handleDpiApply}>OK</button>
        </div>
      )}
      <div className="ruler-panel__row">
        <label className="ruler-panel__label">{t('ruler.width')}</label>
        <input
          className="ruler-panel__input"
          value={wInput}
          onChange={e => setWInput(e.target.value)}
          onBlur={() => applySize(wInput, hInput)}
          onKeyDown={e => e.key === 'Enter' && applySize(wInput, hInput)}
        />
        <span className="ruler-panel__unit">cm</span>
      </div>
      <div className="ruler-panel__row">
        <label className="ruler-panel__label">{t('ruler.height')}</label>
        <input
          className="ruler-panel__input"
          value={hInput}
          onChange={e => setHInput(e.target.value)}
          onBlur={() => applySize(wInput, hInput)}
          onKeyDown={e => e.key === 'Enter' && applySize(wInput, hInput)}
        />
        <span className="ruler-panel__unit">cm</span>
      </div>
      <div className="ruler-panel__info">
        {px2cm(bounds.w, pxPerCm)} × {px2cm(bounds.h, pxPerCm)} cm
      </div>
    </div>
  );
};

export default RulerPanel;
