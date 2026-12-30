import React, { useEffect, useRef, useState } from 'react';
import { useModalKeyboard } from '../hooks/useModalKeyboard';
import { useTranslation } from 'react-i18next';
import {
  X, ChevronDown, Link2, FileText, PenLine, LayoutTemplate, KanbanSquare, GanttChartSquare,
  Sigma, Table2, CalendarDays, StickyNote, Import, Mic, Bookmark, MousePointerClick, FileArchive,
} from 'lucide-react';
import './UnifiedAddModal.scss';

/**
 * Modale unifiée de création : un seul geste pour ajouter n'importe quel type
 * de contenu à Alcove. Remplace le patchwork de boutons dispersés
 * (PadSidebar "New", Dashboard "Nouveau canvas/document", CommandPalette,
 * HomeHub, MainMenu…) par une entrée unique.
 *
 * Deux zones :
 *  - Ingérer : contenu externe transformé par l'IA (web, PDF, YouTube, audio,
 *    vidéo, vault Obsidian). Ouvre les dialogues existants (AddFromLink,
 *    ObsidianImport) — pas de duplication de logique.
 *  - Créer   : les 7 types de pad natifs. Ouvre directement le pad via les
 *    fonctions createNew* de usePadTabs.
 */

interface Props {
  onClose: () => void;
  onIngest: () => void;                // → ouvre AddFromLink
  onImportObsidian: () => void;        // → ouvre ObsidianImport
  onImportRecall: () => void;          // → ouvre RecallImport
  onImportBookmarks: () => void;       // → ouvre BookmarksImport
  onImportDocx: () => void;            // → ouvre StructuredImport (docx)
  onImportPdf: () => void;             // → ouvre StructuredImport (pdf)
  onImportConfluence: () => void;      // → ouvre StructuredImport (confluence)
  onShowBookmarklet: () => void;       // → ouvre BookmarkletDialog
  onQuickCapture: () => void;          // → ouvre QuickCapture (note express)
  onCreateCanvas: () => void;
  onCreateDocument: () => void;
  onCreateKanban: () => void;
  onCreateGantt: () => void;
  onCreateLatex: () => void;
  onCreateDatabase: () => void;
  onCreateDaily: () => void;
  /** Secondary path: template gallery. Never required to start. */
  onShowTemplates?: () => void;
}

interface Tile {
  key: string;
  icon: React.ReactNode;
  title: string;
  hint: string;
  onClick: () => void;
  accent?: 'ingest' | 'create';
}

export default function UnifiedAddModal({
  onClose, onIngest, onImportObsidian, onImportRecall, onImportBookmarks, onShowBookmarklet, onQuickCapture,
  onImportDocx, onImportPdf, onImportConfluence,
  onCreateCanvas, onCreateDocument, onCreateKanban, onCreateGantt,
  onCreateLatex, onCreateDatabase, onCreateDaily, onShowTemplates,
}: Props) {
  const { t } = useTranslation();
  const closeAfter = (fn: () => void) => () => { fn(); onClose(); };

  const ingestTiles: Tile[] = [
    {
      key: 'link',
      icon: <Link2 size={20} />,
      title: t('add.link'),
      hint: t('add.linkHint'),
      onClick: closeAfter(onIngest),
      accent: 'ingest',
    },
    {
      key: 'note',
      icon: <StickyNote size={20} />,
      title: t('add.quickCapture'),
      hint: t('add.quickCaptureHint'),
      onClick: closeAfter(onQuickCapture),
      accent: 'ingest',
    },
    {
      key: 'obsidian',
      icon: <Import size={20} />,
      title: t('add.obsidian'),
      hint: t('add.obsidianHint'),
      onClick: closeAfter(onImportObsidian),
      accent: 'ingest',
    },
    {
      key: 'recall',
      icon: <Import size={20} />,
      title: t('add.recall'),
      hint: t('add.recallHint'),
      onClick: closeAfter(onImportRecall),
      accent: 'ingest',
    },
    {
      key: 'bookmarks',
      icon: <Bookmark size={20} />,
      title: t('add.bookmarks'),
      hint: t('add.bookmarksHint'),
      onClick: closeAfter(onImportBookmarks),
      accent: 'ingest',
    },
    {
      key: 'docx',
      icon: <FileText size={20} />,
      title: t('add.docx'),
      hint: t('add.docxHint'),
      onClick: closeAfter(onImportDocx),
      accent: 'ingest',
    },
    {
      key: 'pdf',
      icon: <FileText size={20} />,
      title: t('add.pdf'),
      hint: t('add.pdfHint'),
      onClick: closeAfter(onImportPdf),
      accent: 'ingest',
    },
    {
      key: 'confluence',
      icon: <FileArchive size={20} />,
      title: t('add.confluence'),
      hint: t('add.confluenceHint'),
      onClick: closeAfter(onImportConfluence),
      accent: 'ingest',
    },
    {
      key: 'bookmarklet',
      icon: <MousePointerClick size={20} />,
      title: t('add.bookmarklet'),
      hint: t('add.bookmarkletHint'),
      onClick: closeAfter(onShowBookmarklet),
      accent: 'ingest',
    },
  ];

  // Creation first, drawing page first of all: the obvious gesture is
  // a blank page ready to draw on, templates stay a secondary tile.
  const createTiles: Tile[] = [
    {
      key: 'canvas',
      icon: <PenLine size={20} />,
      title: t('create.blankDrawing'),
      hint: t('create.blankDrawingHint'),
      onClick: closeAfter(onCreateCanvas),
      accent: 'create',
    },
    {
      key: 'document',
      icon: <FileText size={20} />,
      title: t('command.typeDocument'),
      hint: t('add.documentHint'),
      onClick: closeAfter(onCreateDocument),
      accent: 'create',
    },
    {
      key: 'kanban',
      icon: <KanbanSquare size={20} />,
      title: t('command.typeKanban'),
      hint: t('add.kanbanHint'),
      onClick: closeAfter(onCreateKanban),
      accent: 'create',
    },
    {
      key: 'gantt',
      icon: <GanttChartSquare size={20} />,
      title: t('command.typeGantt'),
      hint: t('add.ganttHint'),
      onClick: closeAfter(onCreateGantt),
      accent: 'create',
    },
    {
      key: 'database',
      icon: <Table2 size={20} />,
      title: t('add.database'),
      hint: t('add.databaseHint'),
      onClick: closeAfter(onCreateDatabase),
      accent: 'create',
    },
    {
      key: 'latex',
      icon: <Sigma size={20} />,
      title: t('command.typeLatex'),
      hint: t('add.latexHint'),
      onClick: closeAfter(onCreateLatex),
      accent: 'create',
    },
    {
      key: 'daily',
      icon: <CalendarDays size={20} />,
      title: t('add.daily'),
      hint: t('add.dailyHint'),
      onClick: closeAfter(onCreateDaily),
      accent: 'create',
    },
    ...(onShowTemplates ? [{
      key: 'templates',
      icon: <LayoutTemplate size={20} />,
      title: t('create.fromTemplate'),
      hint: t('create.fromTemplateHint'),
      onClick: closeAfter(onShowTemplates),
      accent: 'create' as const,
    }] : []),
  ];

  // Scroll affordance (#117): on a phone the lower tiles were cut off
  // with nothing saying the sheet scrolls. Track whether more content
  // sits below the fold; the fade + chevron disappear at the bottom.
  const sheetRef = useRef<HTMLDivElement>(null);
  const [moreBelow, setMoreBelow] = useState(false);
  useEffect(() => {
    const el = sheetRef.current;
    if (!el) return;
    const update = () => setMoreBelow(el.scrollHeight - el.scrollTop - el.clientHeight > 8);
    update();
    el.addEventListener('scroll', update, { passive: true });
    const ro = typeof ResizeObserver === 'function' ? new ResizeObserver(update) : null;
    ro?.observe(el);
    return () => { el.removeEventListener('scroll', update); ro?.disconnect(); };
  }, []);

  // Focus le premier bouton pour la nav clavier ; Échap ferme cette
  // surface seule (pas le dashboard derrière), Tab reste piégé,
  // le focus revient à l'ouvreur (contrat modal partagé).
  const firstTileRef = useRef<HTMLButtonElement>(null);
  useModalKeyboard(sheetRef, onClose, firstTileRef);

  const renderTile = (tile: Tile, idx: number, section: 'ingest' | 'create') => (
    <button
      key={tile.key}
      ref={section === 'create' && idx === 0 ? firstTileRef : undefined}
      className={`unified-add__tile unified-add__tile--${tile.accent}`}
      onClick={tile.onClick}
      type="button"
    >
      <span className="unified-add__tile-icon">{tile.icon}</span>
      <span className="unified-add__tile-body">
        <span className="unified-add__tile-title">{tile.title}</span>
        <span className="unified-add__tile-hint">{tile.hint}</span>
      </span>
    </button>
  );

  return (
    <div
      className="unified-add__backdrop"
      onClick={e => { if (e.target === e.currentTarget) onClose(); }}
      role="dialog"
      aria-modal="true"
      aria-labelledby="unified-add-title"
    >
      <div className="unified-add" ref={sheetRef}>
        <header className="unified-add__header">
          <h2 id="unified-add-title" className="unified-add__title">{t('add.title')}</h2>
          <button className="unified-add__close" onClick={onClose} aria-label={t('common.close')}>
            <X size={18} />
          </button>
        </header>

        <section className="unified-add__section">
          <div className="unified-add__section-label">
            <FileText size={12} /> {t('add.create')} <span className="unified-add__section-hint">{t('add.createHint')}</span>
          </div>
          <div className="unified-add__grid unified-add__grid--create">
            {createTiles.map((tile, i) => renderTile(tile, i, 'create'))}
          </div>
        </section>

        <section className="unified-add__section">
          <div className="unified-add__section-label">
            <Mic size={12} /> {t('add.ingest')} <span className="unified-add__section-hint">{t('add.ingestHint')}</span>
          </div>
          <div className="unified-add__grid unified-add__grid--ingest">
            {ingestTiles.map((tile, i) => renderTile(tile, i, 'ingest'))}
          </div>
        </section>
      </div>
      {moreBelow && (
        <div className="unified-add__scroll-hint" aria-hidden="true">
          <ChevronDown size={18} />
        </div>
      )}
    </div>
  );
}
