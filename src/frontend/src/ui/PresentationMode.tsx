import React, { useState, useEffect, useCallback, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import i18n from '../i18n';
import type { ExcalidrawImperativeAPI } from '@atyrode/excalidraw/types';
import type { ExcalidrawElement } from '@atyrode/excalidraw/element/types';
import { usePresentationFullscreen } from '../hooks/usePresentationFullscreen';
import './PresentationMode.scss';

interface Slide {
  id: string;
  label: string;
  elements: readonly ExcalidrawElement[];
}

interface Props {
  excalidrawAPI: ExcalidrawImperativeAPI;
  onClose: () => void;
}

/* Group non-frame elements into clusters by proximity (simple grid bucketing) */
function clusterElements(elements: readonly ExcalidrawElement[]): ExcalidrawElement[][] {
  if (!elements.length) return [];

  // Sort by x position to cluster left→right
  const sorted = [...elements].filter(el => !el.isDeleted && el.type !== 'frame');
  if (!sorted.length) return [];

  // Find bounding box
  const xs = sorted.map(el => el.x);
  const ys = sorted.map(el => el.y);
  const minX = Math.min(...xs);
  const maxX = Math.max(...xs.map((x, i) => x + (sorted[i]?.width || 0)));
  const totalW = maxX - minX;

  // If everything fits in one screen worth (~1600px) → single slide
  if (totalW < 2000) return [sorted];

  // Bucket into columns of ~1200px
  const BUCKET = 1400;
  const buckets = new Map<number, ExcalidrawElement[]>();
  for (const el of sorted) {
    const key = Math.floor((el.x - minX) / BUCKET);
    if (!buckets.has(key)) buckets.set(key, []);
    buckets.get(key)!.push(el);
  }
  return Array.from(buckets.values()).filter(b => b.length > 0);
}

function buildSlides(api: ExcalidrawImperativeAPI): Slide[] {
  const elements = api.getSceneElements().filter((el) => !el.isDeleted);
  const frames = elements.filter((el) => el.type === 'frame');

  if (frames.length > 0) {
    // Sort frames by x position (left→right)
    const sorted = [...frames].sort((a, b) => a.x - b.x);
    return sorted.map((frame, i) => ({
      id: frame.id,
      label: ('name' in frame ? frame.name : null) || i18n.t('presentation.slide', { number: i + 1 }),
      // Include the frame itself + all elements inside it
      elements: elements.filter((el) => el.frameId === frame.id || el.id === frame.id),
    }));
  }

  // No frames — cluster elements spatially
  const clusters = clusterElements(elements);
  if (clusters.length <= 1) {
    return [{ id: 'all', label: i18n.t('presentation.fullView'), elements }];
  }
  return clusters.map((els, i) => ({
    id: `cluster-${i}`,
    label: i18n.t('presentation.slide', { number: i + 1 }),
    elements: els,
  }));
}

export default function PresentationMode({ excalidrawAPI, onClose }: Props) {
  const { t } = useTranslation();
  const [slides] = useState<Slide[]>(() => buildSlides(excalidrawAPI));
  const [current, setCurrent] = useState(0);
  const exitRef = useRef<HTMLButtonElement>(null);

  // True fullscreen when the browser allows it; browser-level exit
  // (Esc in fullscreen) closes presentation cleanly (issue #71).
  usePresentationFullscreen(onClose);

  // Focus the exit control on open, restore focus to the opener on close.
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    exitRef.current?.focus();
    return () => opener?.focus?.();
  }, []);

  const goTo = useCallback((idx: number) => {
    if (idx < 0 || idx >= slides.length) return;
    const slide = slides[idx];
    if (!slide) return;
    setCurrent(idx);
    // Use all elements if slide has none (shouldn't happen)
    const targets = slide.elements.length ? slide.elements : excalidrawAPI.getSceneElements();
    excalidrawAPI.scrollToContent(targets, { fitToViewport: true });
  }, [slides, excalidrawAPI]);

  // Initial scroll
  useEffect(() => { if (slides.length) goTo(0); }, []); // eslint-disable-line

  // Keyboard navigation
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      // Don't steal events from inputs
      const target = e.target as HTMLElement;
      if (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable) return;
      if (e.key === 'ArrowRight' || e.key === 'ArrowDown' || e.key === 'PageDown') {
        e.preventDefault();
        goTo(Math.min(current + 1, slides.length - 1));
      } else if (e.key === ' ') {
        // A focused button keeps its native Space activation.
        if (target.tagName === 'BUTTON') return;
        e.preventDefault();
        goTo(Math.min(current + 1, slides.length - 1));
      } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp' || e.key === 'PageUp') {
        e.preventDefault();
        goTo(Math.max(current - 1, 0));
      } else if (e.key === 'Home') {
        e.preventDefault();
        goTo(0);
      } else if (e.key === 'End') {
        e.preventDefault();
        goTo(slides.length - 1);
      } else if (e.key === 'Escape')
        onClose();
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [current, goTo, slides.length, onClose]);

  if (slides.length === 0) {
    return (
      <div className="pres-mode" role="dialog" aria-modal="true" aria-label={t('presentation.exit')}>
        <div className="pres-mode__empty">
          <p>{t('presentation.emptyCanvas')}</p>
          <button onClick={onClose} className="pres-mode__close-btn">{t('common.close')}</button>
        </div>
      </div>
    );
  }

  const hasFrames = excalidrawAPI.getSceneElements().some((el) => el.type === 'frame' && !el.isDeleted);

  return (
    <div className="pres-mode" role="dialog" aria-modal="true" aria-label={t('presentation.navLabel')}>
      {/* Slide counter top-center */}
      <div className="pres-mode__counter-badge" aria-live="polite">
        {current + 1} / {slides.length}
        {!hasFrames && <span className="pres-mode__counter-hint"> {t('presentation.autoMode')}</span>}
      </div>

      {/* Controls overlay — bottom bar */}
      <div className="pres-mode__bar">
        <div className="pres-mode__thumbnails">
          {slides.map((s, i) => (
            <button
              key={s.id}
              type="button"
              className={`pres-mode__thumb${i === current ? ' pres-mode__thumb--active' : ''}`}
              onClick={() => goTo(i)}
              aria-label={t('presentation.counter', { current: i + 1, total: slides.length, label: s.label })}
              aria-current={i === current ? 'true' : undefined}
            >
              <span className="pres-mode__thumb-num">{i + 1}</span>
              <span className="pres-mode__thumb-label">{s.label}</span>
            </button>
          ))}
        </div>

        <div className="pres-mode__nav">
          <button
            type="button"
            className="pres-mode__nav-btn"
            onClick={() => goTo(Math.max(current - 1, 0))}
            disabled={current === 0}
            aria-label={t('presentation.previous')}
          >
            <span aria-hidden="true">‹</span>
          </button>
          <button
            type="button"
            className="pres-mode__nav-btn"
            onClick={() => goTo(Math.min(current + 1, slides.length - 1))}
            disabled={current === slides.length - 1}
            aria-label={t('presentation.next')}
          >
            <span aria-hidden="true">›</span>
          </button>
        </div>

        <button type="button" ref={exitRef} className="pres-mode__exit" onClick={onClose} aria-label={t('presentation.exit')}>{t('presentation.quit')}</button>
      </div>

      {/* Keyboard hint */}
      <div className="pres-mode__hint-bar">
        {t('presentation.hint')}
      </div>
    </div>
  );
}
