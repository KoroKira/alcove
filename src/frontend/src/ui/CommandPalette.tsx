import React, { useState, useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Search, FileText, CalendarDays, Network,
  Grid2X2, Grid3X3, Plus, Columns3, GanttChart, Zap, Upload, BookOpen, LifeBuoy, Link2, Telescope, Table2, Sigma, Pencil, Keyboard,
  User, Settings, Archive, PenLine, Paperclip } from 'lucide-react';
import { Tab } from '../hooks/usePadTabs';
import { fuzzyFilter, fuzzyScore } from '../lib/fuzzy';
import { cleanSnippet } from '../lib/plainText';
import { apiV1, type ApiAttachmentSearchResult, type ApiSearchResult, type ApiSourcedAnswer } from '../api/client';
import { useWorkspaceScope } from '../hooks/useWorkspaceScope';
import { useIsPhone } from '../hooks/useIsPhone';
import { fetchPadPage } from '../lib/padLibrary';
import { Kbd } from './primitives';
import './CommandPalette.scss';

interface Command {
  id: string;
  label: string;
  /** Extra search terms (synonyms / other locales), matched but not shown. */
  keywords?: string;
  icon: React.ReactNode;
  kbd?: string;
  action: () => void;
}

interface Props {
  tabs: Tab[];
  onSelectPad: (id: string, tab?: Tab) => void;
  onClose: () => void;
  onNewCanvas: () => void;
  onNewDocument: () => void;
  /** Create a document pad titled after the current query and open it.
      Offered whenever a search has no exact-title pad, so a fruitless
      search is never a dead end. Absent in read-only contexts. */
  onCreatePadWithTitle?: (title: string) => void;
  /** Same, for a blank canvas titled after the query. */
  onCreateCanvasWithTitle?: (title: string) => void;
  onNewKanban?: () => void;
  onNewGantt?: () => void;
  onNewDatabase?: () => void;
  onDailyNote: () => void;
  onGraph: () => void;
  onDashboard: () => void;
  onToggleGrid: () => void;
  onQuickCapture?: () => void;
  onImportObsidian?: () => void;
  onFlashcardStudio?: () => void;
  onOpenGuide?: () => void;
  onShortcuts?: () => void;
  onAddFromLink?: () => void;
  onSmartResearch?: () => void;
  onAccount?: () => void;
  onSettings?: () => void;
  onExportZip?: () => void;
}

const CommandPalette: React.FC<Props> = ({
  tabs, onSelectPad, onClose,
  onNewCanvas, onNewDocument, onCreatePadWithTitle, onCreateCanvasWithTitle, onNewKanban, onNewGantt, onNewDatabase, onDailyNote, onGraph,
  onDashboard, onToggleGrid, onQuickCapture, onImportObsidian, onFlashcardStudio,
  onOpenGuide, onAddFromLink, onSmartResearch, onShortcuts,
  onAccount, onSettings, onExportZip,
}) => {
  const { t } = useTranslation();
  const isPhone = useIsPhone();
  const workspaceScope = useWorkspaceScope();
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    inputRef.current?.focus();
    return () => {
      if (previousFocus?.isConnected) previousFocus.focus();
    };
  }, []);

  // Full-text results (ex-⌘K SearchDialog): debounced, stale-response guarded.
  const [fullResults, setFullResults] = useState<ApiSearchResult[]>([]);
  const [attachmentResults, setAttachmentResults] = useState<ApiAttachmentSearchResult[]>([]);
  // Sourced answer (#467), tagged with its query so a stale answer
  // never renders under a newer question.
  const [sourcedAnswer, setSourcedAnswer] = useState<{ q: string; answer: ApiSourcedAnswer } | null>(null);
  const [answerFailedFor, setAnswerFailedFor] = useState<string | null>(null);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState(false);
  const requestIdRef = useRef(0);

  useEffect(() => {
    const q = query.trim();
    const requestId = ++requestIdRef.current;
    if (q.length < 2) {
      setFullResults([]);
      setAttachmentResults([]);
      setSourcedAnswer(null);
      setSearching(false);
      setSearchError(false);
      return;
    }
    setSearching(true);
    setSearchError(false);
    const timer = setTimeout(() => {
      // Attachment hits (#466) ride along but never block pad
      // results: a failure there just shows no attachment group.
      apiV1.searchAttachments(q, 20, workspaceScope)
        .then(next => {
          if (requestId === requestIdRef.current) setAttachmentResults(next);
        })
        .catch(() => {
          if (requestId === requestIdRef.current) setAttachmentResults([]);
        });
      // Question-shaped queries (2+ words or "?") also get the
      // sourced answer panel; single-word lookups stay a pure
      // switcher. Failure hides the panel, never the results.
      if (q.split(/\s+/).length >= 2 || q.endsWith('?')) {
        apiV1.searchAnswer(q, workspaceScope)
          .then(answer => {
            if (requestId === requestIdRef.current) setSourcedAnswer({ q, answer });
          })
          .catch(() => {
            if (requestId === requestIdRef.current) {
              setSourcedAnswer(null);
              setAnswerFailedFor(q);
            }
          });
      } else {
        setSourcedAnswer(null);
      }
      apiV1.search(q, 50, workspaceScope)
        .then(next => {
          if (requestId === requestIdRef.current) setFullResults(next);
        })
        .catch(() => {
          if (requestId === requestIdRef.current) {
            setFullResults([]);
            setSearchError(true);
          }
        })
        .finally(() => {
          if (requestId === requestIdRef.current) setSearching(false);
        });
    // 130 ms: the backend answers in ~10 ms on a 600-pad library and
    // stays bounded at scale, so the old 250 ms debounce was most of
    // the perceived search latency (fluidity lot 2026-12-20). The
    // request-id guard above drops stale responses either way.
    }, 130);
    return () => clearTimeout(timer);
  }, [query, workspaceScope]);

  // Title candidates from the server (boot paginé 2026-12-20):
  // the palette no longer holds the whole library to fuzzy-rank,
  // so a bounded title-substring page (<=50) plus the shell-known
  // tabs feed the same fuzzy ranking. Exact-title existence (the
  // create-from-search gate) is one bounded server check, not a
  // scan of every title in memory.
  const [titleCandidates, setTitleCandidates] = useState<Tab[] | null>(null);
  const [exactTitleFor, setExactTitleFor] = useState<string | null>(null);
  const titleRequestRef = useRef(0);
  useEffect(() => {
    const q = query.trim();
    const requestId = ++titleRequestRef.current;
    if (!q) {
      setTitleCandidates(null);
      setExactTitleFor(null);
      return;
    }
    const timer = setTimeout(() => {
      fetchPadPage({ workspaceId: workspaceScope, titleQuery: q, sort: 'updated', limit: 50 })
        .then(page => {
          if (requestId === titleRequestRef.current) setTitleCandidates(page.items);
        })
        .catch(() => {
          if (requestId === titleRequestRef.current) setTitleCandidates(null);
        });
      fetchPadPage({ workspaceId: workspaceScope, titleExact: q, limit: 1 })
        .then(page => {
          if (requestId === titleRequestRef.current && page.items.length > 0) {
            setExactTitleFor(q.toLowerCase());
          }
        })
        .catch(() => { /* create gate falls back to known tabs */ });
    }, 200);
    return () => clearTimeout(timer);
  }, [query, workspaceScope]);

  const wrap = (fn: () => void) => () => { fn(); onClose(); };

  const commands: Command[] = [
    { id: 'new-canvas',   label: t('command.newCanvas'),    icon: <PenLine size={15} />, kbd: '⌘⇧D', keywords: 'dessin dessiner draw drawing blank vierge page tableau blanc whiteboard sketch croquis canvas nouveau', action: wrap(onNewCanvas) },
    { id: 'new-doc',      label: t('command.newNote'),      icon: <FileText size={15} />,      action: wrap(onNewDocument) },
    ...(onNewKanban ? [{ id: 'new-kanban', label: t('command.newKanban'),  icon: <Columns3 size={15} />, action: wrap(onNewKanban) }] : []),
    ...(onNewGantt  ? [{ id: 'new-gantt',  label: t('command.newGantt'),   icon: <GanttChart size={15} />, action: wrap(onNewGantt) }] : []),
    ...(onNewDatabase ? [{ id: 'new-database', label: t('command.newDatabase'), icon: <Table2 size={15} />, action: wrap(onNewDatabase) }] : []),
    { id: 'daily',        label: t('command.dailyNote'),    icon: <CalendarDays size={15} />, kbd: '⌘T',  action: wrap(onDailyNote) },
    { id: 'graph',        label: t('command.graph'),        icon: <Network size={15} />,      kbd: '⌘⇧G', action: wrap(onGraph) },
    { id: 'dashboard',    label: t('command.dashboard'),    icon: <Grid2X2 size={15} />,      kbd: '⌘D',  action: wrap(onDashboard) },
    { id: 'grid',         label: t('command.toggleGrid'),   icon: <Grid3X3 size={15} />,      kbd: '⌘G',  action: wrap(onToggleGrid) },
    // Account (MCP/webhooks), settings (tokens/restore) and the full ZIP
    // export used to hide in the canvas hamburger menu only.
    ...(onAccount   ? [{ id: 'account',    label: t('command.account'),   icon: <User size={15} />,     keywords: 'compte account konto cuenta profil profile mcp webhook webhooks', action: wrap(onAccount) }] : []),
    ...(onSettings  ? [{ id: 'settings',   label: t('command.settings'),  icon: <Settings size={15} />, keywords: 'réglages reglages paramètres parametres settings einstellungen ajustes restauration restore wiederherstellung restauración api tokens invitations', action: wrap(onSettings) }] : []),
    ...(onExportZip ? [{ id: 'export-zip', label: t('command.exportAll'), icon: <Archive size={15} />,  keywords: 'export exporter zip archive sauvegarde backup télécharger download', action: wrap(onExportZip) }] : []),
    ...(onQuickCapture    ? [{ id: 'quick-capture', label: t('command.quickCapture'), icon: <Zap size={15} />, kbd: '⌘⇧N', action: wrap(onQuickCapture) }] : []),
    ...(onAddFromLink     ? [{ id: 'add-from-link', label: t(isPhone ? 'command.addFromLinkShort' : 'command.addFromLink'), icon: <Link2 size={15} />, action: wrap(onAddFromLink) }] : []),
    ...(onSmartResearch   ? [{ id: 'smart-research', label: t(isPhone ? 'command.smartResearchShort' : 'command.smartResearch'), icon: <Telescope size={15} />, action: wrap(onSmartResearch) }] : []),
    ...(onImportObsidian  ? [{ id: 'import-obsidian', label: t('command.importObsidian'), icon: <Upload size={15} />, action: wrap(onImportObsidian) }] : []),
    ...(onFlashcardStudio ? [{ id: 'flashcard-studio', label: t('command.flashcardStudio'), icon: <BookOpen size={15} />, action: wrap(onFlashcardStudio) }] : []),
    ...(onOpenGuide       ? [{ id: 'open-guide', label: t('command.openGuide'), icon: <LifeBuoy size={15} />, action: wrap(onOpenGuide) }] : []),
    ...(onShortcuts       ? [{ id: 'open-shortcuts', label: t('command.openShortcuts'), icon: <Keyboard size={15} />, kbd: '⌘/', action: wrap(onShortcuts) }] : []),
  ];

  const q = query.trim();

  // Fuzzy-rank commands by label.
  // Score label and keywords separately and keep the best: concatenating
  // them lets the greedy subsequence matcher consume early letters in
  // the label and miss an exact keyword word ("dessin" must rank the
  // blank drawing page first, not an unrelated command).
  const matchedCommands = commands
    .map(c => ({
      c,
      score: Math.max(
        fuzzyScore(q, c.label) ?? -1,
        c.keywords ? (fuzzyScore(q, c.keywords) ?? -1) : -1,
      ),
    }))
    .filter(r => !q || r.score >= 0)
    .sort((a, b) => (q ? b.score - a.score : 0))
    .map(r => r.c);

  // Pads: fuzzy-rank by title when searching; otherwise show the most recently
  // updated first (a proper "jump to what I was working on" switcher). Scratch
  // pad always floats to the top of the recency list.
  const candidateTabs = titleCandidates
    ? [...titleCandidates, ...tabs.filter(tab => !titleCandidates.some(c => c.id === tab.id))]
    : tabs;
  const matchedPads = q
    ? fuzzyFilter(candidateTabs, q, t => t.title).map(r => r.item).slice(0, 12)
    : [...tabs]
        .sort((a, b) => {
          if (a.isScratch !== b.isScratch) return a.isScratch ? -1 : 1;
          return new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime();
        })
        .slice(0, 8);

  // When the user is actively searching, prioritise pads (switcher intent);
  // with an empty query, lead with commands as an action menu.
  type Item =
    | { kind: 'cmd'; cmd: Command }
    | { kind: 'pad'; tab: Tab }
    | { kind: 'result'; result: ApiSearchResult }
    | { kind: 'attachment'; result: ApiAttachmentSearchResult }
    | { kind: 'create'; padType: 'document' | 'canvas' };
  const cmdItems: Item[] = matchedCommands.map(c => ({ kind: 'cmd' as const, cmd: c }));
  const padItems: Item[] = matchedPads.map(t => ({ kind: 'pad' as const, tab: t }));
  // Full-text hits, minus pads already shown by title match.
  const shownPadIds = new Set(matchedPads.map(t => t.id));
  const resultItems: Item[] = (q.length >= 2 ? fullResults : [])
    .filter(r => !shownPadIds.has(r.pad_id))
    .slice(0, 12)
    .map(r => ({ kind: 'result' as const, result: r }));
  // "Create the pad I just searched for": always last while searching
  // (secondary when there are hits, the only way out when there are
  // none), unless a pad already carries exactly that title. The title
  // is capped at the API's 100-char display-name limit.
  const createTitle = q.slice(0, 100).trimEnd();
  const hasExactTitle = exactTitleFor === q.toLowerCase()
    || candidateTabs.some(tab => tab.title.trim().toLowerCase() === q.toLowerCase());
  const attachmentItems: Item[] = (q.length >= 2 ? attachmentResults : [])
    .slice(0, 8)
    .map(r => ({ kind: 'attachment' as const, result: r }));
  const createItems: Item[] = createTitle && !hasExactTitle
    ? [
        ...(onCreatePadWithTitle ? [{ kind: 'create' as const, padType: 'document' as const }] : []),
        ...(onCreateCanvasWithTitle ? [{ kind: 'create' as const, padType: 'canvas' as const }] : []),
      ]
    : [];
  const items: Item[] = q
    ? [...padItems, ...resultItems, ...attachmentItems, ...cmdItems, ...createItems]
    : [...cmdItems, ...padItems];

  useEffect(() => { setActiveIndex(0); }, [query]);

  useEffect(() => {
    const active = listRef.current?.querySelector('.command-palette__item--active');
    active?.scrollIntoView({ block: 'nearest' });
  }, [activeIndex]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') {
      // Topmost surface wins: without stopPropagation the dashboard's
      // own Escape handler also fired and closed both layers.
      e.preventDefault();
      e.stopPropagation();
      onClose();
      return;
    }
    if (e.key === 'Tab') {
      const focusable = dialogRef.current?.querySelectorAll<HTMLElement>(
        'input:not([disabled]), button:not([disabled]):not([tabindex="-1"]), a[href], [tabindex]:not([tabindex="-1"])',
      );
      if (!focusable?.length) {
        e.preventDefault();
      } else {
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        if (!dialogRef.current?.contains(document.activeElement)) {
          e.preventDefault();
          first?.focus();
        } else if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last?.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first?.focus();
        }
      }
      return;
    }
    if (e.key === 'ArrowDown') { e.preventDefault(); setActiveIndex(i => Math.min(i + 1, items.length - 1)); }
    if (e.key === 'ArrowUp')   { e.preventDefault(); setActiveIndex(i => Math.max(i - 1, 0)); }
    if (e.key === 'Enter') {
      e.preventDefault();
      const item = items[activeIndex];
      if (!item) return;
      if (item.kind === 'cmd') item.cmd.action();
      else if (item.kind === 'create') {
        if (item.padType === 'canvas') onCreateCanvasWithTitle?.(createTitle);
        else onCreatePadWithTitle?.(createTitle);
        onClose();
      }
      else if (item.kind === 'pad') { onSelectPad(item.tab.id, item.tab); onClose(); }
      else { onSelectPad(item.result.pad_id); onClose(); }
    }
  };

  const padTypeMeta = (type?: string): { label: string; icon: React.ReactNode } => {
    switch (type) {
      case 'document': return { label: t('command.typeDocument'), icon: <FileText size={15} /> };
      case 'kanban': return { label: t('command.typeKanban'), icon: <Columns3 size={15} /> };
      case 'gantt': return { label: t('command.typeGantt'), icon: <GanttChart size={15} /> };
      case 'latex': return { label: t('command.typeLatex'), icon: <Sigma size={15} /> };
      case 'database': return { label: t('command.typeDatabase'), icon: <Table2 size={15} /> };
      default: return { label: t('command.typeCanvas'), icon: <Pencil size={15} /> };
    }
  };

  // Group contiguous items of the same kind; each option keeps its flat index
  // so keyboard navigation (aria-activedescendant) and mouse hover agree.
  const groups: { kind: Item['kind']; entries: { item: Item; idx: number }[] }[] = [];
  items.forEach((item, idx) => {
    const last = groups[groups.length - 1];
    if (last && last.kind === item.kind) last.entries.push({ item, idx });
    else groups.push({ kind: item.kind, entries: [{ item, idx }] });
  });

  const listboxId = 'command-palette-listbox';
  const optionId = (idx: number) => `command-palette-option-${idx}`;
  const activeOptionId = items.length > 0 ? optionId(Math.min(activeIndex, items.length - 1)) : undefined;

  return (
    <div className="command-palette-overlay" onClick={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div
        ref={dialogRef}
        className="command-palette"
        role="dialog"
        aria-modal="true"
        aria-label={t('command.placeholder')}
        onKeyDown={handleKeyDown}
      >
        <div className="command-palette__input-wrap">
          <Search size={16} className="command-palette__icon" />
          <input
            ref={inputRef}
            className="command-palette__input"
            role="combobox"
            aria-expanded={items.length > 0}
            aria-controls={items.length > 0 ? listboxId : undefined}
            aria-autocomplete="list"
            aria-activedescendant={activeOptionId}
            aria-label={t('command.placeholder')}
            placeholder={t(isPhone ? 'command.placeholderShort' : 'command.placeholder')}
            value={query}
            onChange={e => setQuery(e.target.value)}
          />
          <span className="command-palette__hint"><Kbd>⌘K</Kbd> ↑↓ · ↵ · Esc</span>
        </div>

        {/* Result count for screen readers; the highlighted option itself is
            announced through aria-activedescendant. */}
        <div role="status" style={{ position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0 0 0 0)', whiteSpace: 'nowrap' }}>
          {items.length > 0 ? t('command.resultsCount', { count: items.length }) : ''}
        </div>

        {q.length >= 2 && (q.split(/\s+/).length >= 2 || q.endsWith('?'))
          && answerFailedFor !== q && (!sourcedAnswer || sourcedAnswer.q !== q) && (
          <section className="command-palette__answer" aria-label={t('command.answerTitle')}>
            <div className="command-palette__answer-title">{t('command.answerTitle')}</div>
            <p className="command-palette__answer-insufficient" role="status">{t('search.loading')}</p>
          </section>
        )}
        {sourcedAnswer && sourcedAnswer.q === q && (
          <section className="command-palette__answer" aria-label={t('command.answerTitle')}>
            <div className="command-palette__answer-title">{t('command.answerTitle')}</div>
            {sourcedAnswer.answer.status === 'insufficient' ? (
              <p className="command-palette__answer-insufficient" role="status">
                {t('command.answerInsufficient')}
              </p>
            ) : (
              <ol className="command-palette__answer-list">
                {sourcedAnswer.answer.citations.map(c => {
                  const anchor = c.page != null
                    ? t('search.attachmentPage', { page: c.page })
                    : c.section
                      ? t('search.attachmentSection', { section: c.section })
                      : null;
                  return (
                    <li key={c.n}>
                      <button
                        type="button"
                        className="command-palette__answer-citation"
                        onClick={() => { onSelectPad(c.pad_id); onClose(); }}
                      >
                        <span className="command-palette__answer-n">[{c.n}]</span>
                        <span className="command-palette__answer-body">
                          <span className="command-palette__answer-excerpt">{cleanSnippet(c.excerpt)}</span>
                          <span className="command-palette__answer-source">
                            {c.attachment_name ? `${c.attachment_name} · ` : ''}{c.pad_name}
                            {anchor ? ` · ${anchor}` : ''}
                          </span>
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ol>
            )}
          </section>
        )}
        {searching && (
          <div className="command-palette__empty" role="status">{t('search.loading')}</div>
        )}
        {searchError && (
          <div className="command-palette__empty" role="alert">{t('command.searchUnavailable')}</div>
        )}
        {items.length === 0 && !searching && !searchError && (
          <div className="command-palette__empty" role="status">{t('search.noResults')}</div>
        )}
        {items.length > 0 && (
        <div className="command-palette__results" ref={listRef} role="listbox" id={listboxId} aria-label={t('command.placeholder')} aria-busy={searching}>

          {groups.map(group => {
            const labelId = `command-palette-group-${group.kind}`;
            return (
              <div key={group.kind} role="group" aria-labelledby={labelId}>
                <div id={labelId} className="command-palette__group-label">
                  {group.kind === 'cmd' ? t('command.groupCommands')
                    : group.kind === 'result' ? t('command.groupResults')
                    : group.kind === 'attachment' ? t('command.groupAttachments')
                    : group.kind === 'create' ? t('command.groupCreate')
                    : t('command.groupPads')}
                </div>
                {group.entries.map(({ item, idx }) => {
                  const isActive = activeIndex === idx;
                  const common = {
                    id: optionId(idx),
                    role: 'option' as const,
                    tabIndex: -1,
                    'aria-selected': isActive,
                    className: `command-palette__item ${isActive ? 'command-palette__item--active' : ''}`,
                    onMouseEnter: () => setActiveIndex(idx),
                  };
                  if (item.kind === 'create') {
                    const isCanvas = item.padType === 'canvas';
                    return (
                      <button
                        key={`create-${item.padType}`}
                        {...common}
                        className={`${common.className} command-palette__item--create`}
                        onClick={() => {
                          if (isCanvas) onCreateCanvasWithTitle?.(createTitle);
                          else onCreatePadWithTitle?.(createTitle);
                          onClose();
                        }}
                      >
                        <span className="command-palette__item-icon">{isCanvas ? <Pencil size={15} /> : <Plus size={15} />}</span>
                        <span className="command-palette__item-label">
                          {t(isCanvas ? 'command.createCanvasNamed' : 'command.createDocumentNamed', { title: createTitle })}
                        </span>
                        <span className="command-palette__item-meta">
                          <span className={`command-palette__item-badge command-palette__item-badge--${item.padType}`}>
                            {t(isCanvas ? 'command.typeCanvas' : 'command.typeDocument')}
                          </span>
                        </span>
                      </button>
                    );
                  }
                  if (item.kind === 'cmd') {
                    const cmd = item.cmd;
                    return (
                      <button key={cmd.id} {...common} onClick={cmd.action}>
                        <span className="command-palette__item-icon">{cmd.icon}</span>
                        <span className="command-palette__item-label">{cmd.label}</span>
                        <span className="command-palette__item-meta">
                          {cmd.kbd && <Kbd>{cmd.kbd}</Kbd>}
                        </span>
                      </button>
                    );
                  }
                  if (item.kind === 'attachment') {
                    const r = item.result;
                    const anchor = r.page != null
                      ? t('search.attachmentPage', { page: r.page })
                      : r.section
                        ? t('search.attachmentSection', { section: r.section })
                        : t('search.attachmentInPad', { pad: r.pad_name });
                    return (
                      <button key={`${r.pad_id}-${r.attachment_name}-${r.page ?? r.section ?? ''}-${r.excerpt}`}
                        {...common} onClick={() => { onSelectPad(r.source_pad_id); onClose(); }}>
                        <span className="command-palette__item-icon command-palette__item-icon--attachment"><Paperclip size={15} /></span>
                        <span className="command-palette__item-label">
                          {r.attachment_name}
                          <span className="command-palette__item-excerpt">{cleanSnippet(r.excerpt)}</span>
                        </span>
                        <span className="command-palette__item-meta">
                          <span className="command-palette__item-badge command-palette__item-badge--attachment">{anchor}</span>
                          <span className="command-palette__item-kbd">{r.pad_name}</span>
                        </span>
                      </button>
                    );
                  }
                  if (item.kind === 'result') {
                    const r = item.result;
                    // Excerpts are raw pad Markdown; show clean prose, not syntax.
                    const excerpt = r.matches[0]?.excerpt ? cleanSnippet(r.matches[0].excerpt) : '';
                    return (
                      <button key={r.pad_id} {...common} onClick={() => { onSelectPad(r.pad_id); onClose(); }}>
                        <span className="command-palette__item-icon"><Search size={15} /></span>
                        <span className="command-palette__item-label">
                          {r.pad_name}
                          {excerpt && <span className="command-palette__item-excerpt">{excerpt}</span>}
                        </span>
                        <span className="command-palette__item-meta">
                          {r.matches.length > 1 && (
                            <span className="command-palette__item-kbd">{t('search.matches', { count: r.matches.length })}</span>
                          )}
                        </span>
                      </button>
                    );
                  }
                  const tab = item.tab;
                  const meta = padTypeMeta(tab.padType);
                  return (
                    <button key={tab.id} {...common} onClick={() => { onSelectPad(tab.id, tab); onClose(); }}>
                      <span className="command-palette__item-icon">{meta.icon}</span>
                      <span className="command-palette__item-label">{tab.title}</span>
                      <span className="command-palette__item-meta">
                        <span className={`command-palette__item-badge command-palette__item-badge--${tab.padType || 'canvas'}`}>
                          {meta.label}
                        </span>
                        {tab.isScratch && <span className="command-palette__item-kbd">{t('command.scratch')}</span>}
                      </span>
                    </button>
                  );
                })}
              </div>
            );
          })}
        </div>
        )}
      </div>
    </div>
  );
};

export default CommandPalette;
