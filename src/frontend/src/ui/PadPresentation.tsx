import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { marked } from 'marked';
import { sanitizeMarkdownHtml } from '../lib/markdownSanitize';
import { ChevronLeft, ChevronRight, NotebookText, X } from 'lucide-react';
import type { KanbanColumn, KanbanData } from '../pad/KanbanPad';
import { usePresentationFullscreen } from '../hooks/usePresentationFullscreen';
import './PadPresentation.scss';

/**
 * Presentation mode for document and kanban pads (issue #71).
 * Canvas pads keep their frame/cluster presenter (PresentationMode.tsx);
 * this overlay covers the structured pads with the same keyboard contract:
 * arrows / Space / PageUp / PageDown navigate, Home / End jump,
 * N toggles speaker notes, Escape exits.
 */

export interface PresentationSlide {
  id: string;
  label: string;
  /** Rendered (sanitized) markdown body — document slides and kanban overview. */
  markdown?: string;
  /** Structured body — one kanban column per slide. */
  column?: KanbanColumn;
  /** Speaker notes, hidden until toggled (N key or button). */
  notes?: string;
}

const NOTES_RE = /<!--\s*(?:notes?|speaker)\s*:\s*([\s\S]*?)-->/gi;

/**
 * Split a markdown document into slides. A new slide starts at a `---`
 * rule or at a level-1/2 heading; fenced code blocks are never split.
 * Speaker notes are HTML comments: `<!-- notes: … -->` (or `speaker:`),
 * removed from the visible body. A document with no heading/rule is a
 * single slide; an empty document yields no slides.
 */
export function buildDocumentSlides(
  content: string,
  fallbackLabel: (index: number) => string,
): PresentationSlide[] {
  const chunks: string[] = [];
  let current: string[] = [];
  let inFence = false;

  const flush = () => {
    const text = current.join('\n').trim();
    if (text) chunks.push(text);
    current = [];
  };

  for (const line of content.split('\n')) {
    if (/^\s*(```|~~~)/.test(line)) inFence = !inFence;
    if (!inFence && /^\s*---+\s*$/.test(line)) {
      flush();
      continue;
    }
    if (!inFence && /^#{1,2}\s+\S/.test(line) && current.some(l => l.trim())) {
      flush();
    }
    current.push(line);
  }
  flush();

  return chunks.map((chunk, i) => {
    const notes: string[] = [];
    const markdown = chunk
      .replace(NOTES_RE, (_match, note: string) => {
        if (note.trim()) notes.push(note.trim());
        return '';
      })
      .trim();
    const heading = markdown.match(/^#{1,6}\s+(.+)$/m)?.[1]
      ?.replace(/[*_`[\]]/g, '')
      .trim();
    return {
      id: `doc-${i}`,
      label: heading || fallbackLabel(i),
      markdown,
      ...(notes.length ? { notes: notes.join('\n\n') } : {}),
    };
  });
}

export interface KanbanSlideLabels {
  overview: string;
  cardsCount: (count: number) => string;
  untitledColumn: string;
  untitledCard: string;
}

/**
 * Kanban slides: an overview (columns + card counts) then one slide per
 * column. Card descriptions become speaker notes so the visible slide
 * stays a scannable list of titles, labels and due dates.
 */
export function buildKanbanSlides(
  data: KanbanData,
  labels: KanbanSlideLabels,
): PresentationSlide[] {
  const columns = data.columns ?? [];
  if (!columns.length) return [];

  const overview = columns
    .map(col => `- **${col.title || labels.untitledColumn}** — ${labels.cardsCount(col.cards.length)}`)
    .join('\n');

  const slides: PresentationSlide[] = [{
    id: 'kanban-overview',
    label: labels.overview,
    markdown: `## ${labels.overview}\n\n${overview}`,
  }];

  for (const col of columns) {
    const notes = col.cards
      .filter(card => card.desc?.trim())
      .map(card => `${card.title || labels.untitledCard} — ${card.desc!.trim()}`)
      .join('\n\n');
    slides.push({
      id: `kanban-${col.id}`,
      label: col.title || labels.untitledColumn,
      column: col,
      ...(notes ? { notes } : {}),
    });
  }
  return slides;
}

interface Props {
  title: string;
  slides: PresentationSlide[];
  onClose: () => void;
}

export default function PadPresentation({ title, slides, onClose }: Props) {
  const { t } = useTranslation();
  const [current, setCurrent] = useState(0);
  const [notesOpen, setNotesOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  usePresentationFullscreen(onClose);

  // Focus the stage on open, hand focus back to the opener on close.
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    rootRef.current?.focus();
    return () => opener?.focus?.();
  }, []);

  const goTo = useCallback((idx: number) => {
    setCurrent(Math.min(Math.max(idx, 0), Math.max(slides.length - 1, 0)));
  }, [slides.length]);

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) return;
      switch (e.key) {
        case 'ArrowRight':
        case 'ArrowDown':
        case 'PageDown':
          e.preventDefault();
          goTo(current + 1);
          break;
        case ' ':
          // A focused button keeps its native Space activation.
          if (target?.tagName === 'BUTTON') return;
          e.preventDefault();
          goTo(current + 1);
          break;
        case 'ArrowLeft':
        case 'ArrowUp':
        case 'PageUp':
          e.preventDefault();
          goTo(current - 1);
          break;
        case 'Home':
          e.preventDefault();
          goTo(0);
          break;
        case 'End':
          e.preventDefault();
          goTo(slides.length - 1);
          break;
        case 'n':
        case 'N':
          setNotesOpen(v => !v);
          break;
        case 'Escape':
          onClose();
          break;
        default:
          break;
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [current, goTo, slides.length, onClose]);

  const slide = slides[current];
  const html = useMemo(
    () => (slide?.markdown
      ? sanitizeMarkdownHtml(marked.parse(slide.markdown, { async: false }) as string)
      : ''),
    [slide],
  );

  return (
    <div
      ref={rootRef}
      className="pad-pres"
      role="dialog"
      aria-modal="true"
      aria-label={t('presentation.dialogLabel', { title })}
      tabIndex={-1}
    >
      <div
        className="pad-pres__progress"
        role="progressbar"
        aria-valuemin={slides.length ? 1 : 0}
        aria-valuemax={slides.length}
        aria-valuenow={slides.length ? current + 1 : 0}
        aria-label={t('presentation.progress')}
      >
        <div
          className="pad-pres__progress-fill"
          style={{ width: slides.length ? `${((current + 1) / slides.length) * 100}%` : '0%' }}
        />
      </div>

      <main className="pad-pres__stage">
        {!slide ? (
          <p className="pad-pres__empty">{t('presentation.empty')}</p>
        ) : slide.column ? (
          <section className="pad-pres__column" aria-label={slide.label}>
            <h2>{slide.label}</h2>
            {slide.column.cards.length === 0 ? (
              <p className="pad-pres__empty">{t('presentation.noCards')}</p>
            ) : (
              <ul className="pad-pres__cards">
                {slide.column.cards.map(card => (
                  <li key={card.id} className="pad-pres__card">
                    <span className="pad-pres__card-title">{card.title || t('kanban.untitled')}</span>
                    {card.labels && card.labels.length > 0 && (
                      <span className="pad-pres__card-labels">
                        {card.labels.map(label => (
                          <span key={label} className="pad-pres__card-label">{label}</span>
                        ))}
                      </span>
                    )}
                    {card.dueDate && <span className="pad-pres__card-due">{card.dueDate}</span>}
                  </li>
                ))}
              </ul>
            )}
          </section>
        ) : (
          <article
            className="pad-pres__markdown"
            aria-label={slide.label}
            dangerouslySetInnerHTML={{ __html: html }}
          />
        )}
      </main>

      {notesOpen && (
        <aside className="pad-pres__notes" aria-label={t('presentation.speakerNotes')}>
          <h3>{t('presentation.speakerNotes')}</h3>
          <p>{slide?.notes || t('presentation.noNotes')}</p>
        </aside>
      )}

      <footer className="pad-pres__bar">
        <span className="pad-pres__counter" aria-live="polite">
          {slides.length
            ? t('presentation.counter', { current: current + 1, total: slides.length, label: slide?.label ?? '' })
            : t('presentation.empty')}
        </span>
        <nav className="pad-pres__nav" aria-label={t('presentation.navLabel')}>
          <button
            type="button"
            className="pad-pres__btn"
            onClick={() => goTo(current - 1)}
            disabled={current === 0}
            aria-label={t('presentation.previous')}
          >
            <ChevronLeft size={16} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="pad-pres__btn"
            onClick={() => goTo(current + 1)}
            disabled={current >= slides.length - 1}
            aria-label={t('presentation.next')}
          >
            <ChevronRight size={16} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="pad-pres__btn"
            onClick={() => setNotesOpen(v => !v)}
            aria-pressed={notesOpen}
            aria-label={t('presentation.toggleNotes')}
          >
            <NotebookText size={16} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="pad-pres__btn pad-pres__btn--exit"
            onClick={onClose}
            aria-label={t('presentation.exit')}
          >
            <X size={16} aria-hidden="true" />
            <span>{t('presentation.quitShort')}</span>
          </button>
        </nav>
        <span className="pad-pres__hint">{t('presentation.hintFull')}</span>
      </footer>
    </div>
  );
}
