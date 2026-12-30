import { withoutFrontmatter } from '../lib/plainText';
import React, { useState, useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import {
  ImagePlus, X, Plus, Search, Grid2X2, Layers, Link as LinkIcon, PenTool,
  List, SlidersHorizontal, Clock3, Bookmark, FileStack, Pin, PinOff, Trash2,
} from 'lucide-react';
import { Tab } from '../hooks/usePadTabs';
import { CanvasTemplate } from '../constants/templates';
import { DocumentTemplate } from '../constants/documentTemplates';
import { UserDocTemplate } from '../constants/userTemplates';
import TemplateGallery, { type CloneStarterOptions, type StarterTemplate } from './TemplateGallery';
import './Dashboard.scss';
import { Badge, Button, IconButton, Input, EmptyState, Skeleton, Select, useToast, useConfirm, Dialog } from './primitives';
import { apiFetch, apiV1 } from '../api/client';
import {
  contentHitsByPad,
  highlightParts,
  matchesTextQuery,
  titleMatchesQuery,
  type ContentHit,
} from '../lib/dashboardSearch';
import { useWorkspaceScope } from '../hooks/useWorkspaceScope';
import { useIsPhone } from '../hooks/useIsPhone';
import { tabListKeyDown } from '../hooks/useTabListKeyboard';
import { withWorkspaceScope, setWorkspaceScope } from '../lib/workspaceScope';
import {
  createSavedView, deleteSavedView, listSavedViews, savedViewErrorMessage, updateSavedView,
  type SavedView, type SavedViewFilters,
} from '../lib/savedViewsApi';
import MorningDigest from './MorningDigest';
import WeeklyDebrief from './WeeklyDebrief';
import { compareText, textList } from '../lib/textValue';
import { prefetchPadEditor } from '../lib/prefetchPad';
import ProvenanceLine, { hasProvenance } from './ProvenanceLine';
import VerificationBadge from './VerificationBadge';
import { fetchPadPage, overlayKnownTabs } from '../lib/padLibrary';
import { useLibrarySummary, usePadLibraryPage } from '../hooks/usePadLibrary';

import { PadBanner } from './PadBanner';
import { BannerMenu } from './BannerMenu';
import { coverFor, getCardFallback, observeBanners, observeCardFallback, type Banner, type CardFallback } from '../lib/padBanner';

interface Props {
  bannerEditing?: boolean;
  initialView?: 'pads' | 'templates' | 'favorites';
  leftOffset?: number;
  /** Shell-known tabs (first page + selected/scratch): optimistic
   *  overlay and offline fallback only. The grid itself pages the
   *  library server-side (boot paginé 2026-12-20). */
  tabs: Tab[];
  /** Pad list still loading: show skeletons, never "no results". */
  isLoadingTabs?: boolean;
  /** #62: tabs already narrowed to a workspace; empty = guided state. */
  workspaceFiltered?: boolean;
  onShowAllWorkspaces?: () => void;
  folders?: string[];
  selectedTabId: string;
  onSelectPad: (padId: string, tab?: Tab) => void;
  /** Ouvre la modale unifiée d'ajout (Ingérer / Créer). Remplace les
   *  anciens boutons Nouveau canvas / Nouveau document. */
  onUnifiedAdd: () => void;
  /** Obvious blank-drawing gesture, no template imposed. */
  onNewCanvas?: () => void;
  onCreateFromTemplate?: (template: CanvasTemplate) => void;
  onCreateDocumentTemplate?: (template: DocumentTemplate) => void;
  onCreateUserTemplate?: (template: UserDocTemplate) => void;
  onCloneStarterTemplate?: (template: StarterTemplate, options?: CloneStarterOptions) => Promise<void>;
  /** Ouvre la session de révision (digest du matin). */
  onStartReview?: () => void;
  /** Ouvre le compilateur de dossier (#500) sur le dossier filtré. */
  onOpenFolderCompile?: (folder: string) => void;
  onClose: () => void;
}

type SortKey = 'updated' | 'created' | 'name' | 'type';

/** Structured real-content mini-preview from GET /api/pad/previews
 *  (backend: services.pad_preview). One shape per non-document kind;
 *  documents keep their text excerpt instead. */
type PadSummary =
  | { kind: 'kanban'; total: number; columns: { title: string; count: number; cards: string[] }[] }
  | { kind: 'gantt'; total: number; tasks: { name: string; start: string; end: string }[] }
  | { kind: 'canvas'; total: number; labels: string[] }
  | { kind: 'latex'; lines: string[] }
  | { kind: 'database'; total: number; columns: string[]; rows: string[][] };
type StatusFilter = 'all' | 'ready' | 'empty' | 'saved';
type VerificationFilter = 'all' | 'verified' | 'expired' | 'needs_review';

/** Card excerpt cleaning, unchanged from the whole-library fetch era:
 *  strip HTML comments, callout blockquotes, markdown markers and
 *  emoji noise, then clip to a miniature-sized line. */
const cleanCardPreview = (value: unknown): string => {
  const cleaned = withoutFrontmatter(String(value || ''))
    // Retire les commentaires HTML (blocs alcove:video etc.)
    .replace(/<!--[\s\S]*?-->/g, '')
    // Retire les callouts blockquote entiers (>...) — souvent la
    // note "Source" injectée par AddFromLink en tête de digest.
    .replace(/^>.*$/gm, '')
    // Titres, gras, italiques, code, ancres wiki
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/\*\*(.*?)\*\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\[\[([^\]|]+)(?:\|[^\]]+)?\]\]/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    // Emojis/markers noise
    .replace(/[👤📅🔗📋✨📚🎬📄🎥🧠]/g, '')
    // Séparateurs et sauts de ligne multiples
    .replace(/\n{2,}/g, ' · ')
    .replace(/^-{3,}$/gm, '')
    .replace(/\s+/g, ' ')
    .trim();
  return cleaned.length > 420 ? `${cleaned.slice(0, 419).trimEnd()}…` : cleaned;
};

/** Backend bound for GET /api/pad/previews?ids= (PREVIEWS_MAX_IDS). */
const PREVIEWS_PAGE_IDS = 200;
type LayoutMode = 'grid' | 'list';

const allTags = (tabs: Tab[]): string[] =>
  textList(tabs.flatMap(t => t.tags || [])).filter(tag => tag !== 'read-later').sort(compareText);

// TYPE_LABELS is now built dynamically using t() inside the component

/** GitHub-style activity heatmap: one cell per day, last 26 weeks. */
const ActivityHeatmap: React.FC = () => {
  const { t } = useTranslation();
  const workspaceScope = useWorkspaceScope();
  const [counts, setCounts] = useState<Record<string, number> | null>(null);

  useEffect(() => {
    apiFetch(withWorkspaceScope('/api/pad/activity', workspaceScope))
      .then(r => r.json())
      .then(d => setCounts(d.counts || {}))
      .catch(() => setCounts({}));
  }, [workspaceScope]);

  if (!counts) return <Skeleton width={26 * 13} height={7 * 13} />;

  const WEEKS = 26;
  const today = new Date();
  // Start on the Monday WEEKS-1 weeks back
  const start = new Date(today);
  start.setDate(start.getDate() - start.getDay() + 1 - (WEEKS - 1) * 7);
  const level = (n: number) => (n === 0 ? 0 : n <= 2 ? 1 : n <= 5 ? 2 : n <= 10 ? 3 : 4);

  const weeks: { date: string; n: number; future: boolean }[][] = [];
  const cursor = new Date(start);
  for (let w = 0; w < WEEKS; w++) {
    const days: { date: string; n: number; future: boolean }[] = [];
    for (let d = 0; d < 7; d++) {
      const iso = cursor.toISOString().slice(0, 10);
      days.push({ date: iso, n: counts[iso] || 0, future: cursor > today });
      cursor.setDate(cursor.getDate() + 1);
    }
    weeks.push(days);
  }

  return (
    <div className="dashboard__heatmap" title={t('dashboard.heatmapTitle')}>
      {weeks.map((week, wi) => (
        <div key={wi} className="dashboard__heatmap-col">
          {week.map(day => (
            <div
              key={day.date}
              className={`dashboard__heatmap-cell${day.future ? ' future' : ` l${level(day.n)}`}`}
              title={`${day.date} — ${day.n} ${t('dashboard.heatmapEdits')}`}
            />
          ))}
        </div>
      ))}
    </div>
  );
};

const Dashboard: React.FC<Props> = ({
  bannerEditing = false,
  initialView = 'pads',
  tabs,
  isLoadingTabs = false,
  workspaceFiltered = false,
  onShowAllWorkspaces,
  folders = [],
  selectedTabId,
  onSelectPad,
  onUnifiedAdd,
  onNewCanvas,
  onCreateFromTemplate,
  onCreateDocumentTemplate,
  onCreateUserTemplate,
  onCloneStarterTemplate,
  onStartReview,
  onOpenFolderCompile,
  onClose,
  leftOffset = 0,
}) => {
  const { t, i18n } = useTranslation();
  const { toast } = useToast();
  const confirm = useConfirm();
  const workspaceScope = useWorkspaceScope();
  const typeLabels: Record<string, string> = {
    canvas: t('dashboard.typeCanvas'),
    document: t('dashboard.typeDocument'),
    kanban: t('dashboard.typeKanban'),
    gantt: t('dashboard.typeGantt'),
    latex: t('dashboard.typeLatex'),
    database: t('dashboard.typeDatabase'),
  };
  const [query, setQuery] = useState('');
  const [sortKey, setSortKey] = useState<SortKey>('updated');
  const [activeView, setActiveView] = useState<'pads' | 'templates'>(initialView === 'templates' ? 'templates' : 'pads');
  const [activeTag, setActiveTag] = useState<string | null>(null);
  const [typeFilter, setTypeFilter] = useState('all');
  const [folderFilter, setFolderFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState<StatusFilter>(initialView === 'favorites' ? 'saved' : 'all');
  const [verificationFilter, setVerificationFilter] = useState<VerificationFilter>('all');
  const [layoutMode, setLayoutMode] = useState<LayoutMode>('grid');
  const [tagsExpanded, setTagsExpanded] = useState(false);
  // Phone dashboard (issue #117): filters + tag chips collapse behind a
  // toggle so the first pads are visible without scrolling past ~600px
  // of chrome. Desktop always shows the zone (CSS), state only gates
  // the phone layout.
  const [filtersOpen, setFiltersOpen] = useState(false);
  // Pinned saved views (#541): named presets over the filters above.
  // Loaded once per dashboard mount; the manage dialog keeps its own
  // optimistic copy so a pin/unpin/delete does not need a full refetch.
  const [savedViews, setSavedViews] = useState<SavedView[] | null>(null);
  const [savedViewsOpen, setSavedViewsOpen] = useState(false);
  const [savedViewsMax, setSavedViewsMax] = useState(30);
  const [savedViewName, setSavedViewName] = useState('');
  const [savedViewBusy, setSavedViewBusy] = useState(false);
  const [savedViewError, setSavedViewError] = useState('');
  const [previews, setPreviews] = useState<Record<string, string>>({});
  const [summaries, setSummaries] = useState<Record<string, PadSummary>>({});
  const [banners, setBanners] = useState<Record<string, Banner>>({});
  useEffect(() => observeBanners((id, banner) => {
    setBanners(prev => ({ ...prev, [id]: banner }));
  }), []);
  // No-image fallback preference (local, chosen in the banner menu):
  // content excerpt by default, generated banner as the alternative.
  const [cardFallback, setCardFallback] = useState<CardFallback>(getCardFallback);
  useEffect(() => observeCardFallback(setCardFallback), []);
  const [editor, setEditor] = useState<{ tab: Tab; x: number; y: number }>();
  const [contentImages, setContentImages] = useState<Record<string, string>>({});
  const [emptyPadIds, setEmptyPadIds] = useState<Set<string>>(new Set());
  const [previewsLoading, setPreviewsLoading] = useState(true);
  const searchRef = useRef<HTMLInputElement>(null);
  // Card grid keyboard navigation (issue #33): one card in the Tab
  // order (the last focused one, else the selected pad's card, else
  // the first), arrows walk the rendered cards. Keys are zone:id
  // because the resume row can repeat a pad shown in the main grid.
  const libraryRef = useRef<HTMLDivElement>(null);
  const [rovingCardKey, setRovingCardKey] = useState<string | null>(null);
  const lastCardFocusRef = useRef<{ key: string; index: number } | null>(null);
  const focusInLibraryRef = useRef(false);
  // Toggle Text ⇄ AI dans la barre de recherche — le geste Recall qui
  // bascule la même input entre plein-texte (titres + contenu) et sémantique
  // (embedding + KNN sur le RAG). Persisté en localStorage pour rester
  // sur le mode que l'utilisateur préfère d'une session à l'autre.
  const [searchMode, setSearchMode] = useState<'text' | 'ai'>(
    () => (localStorage.getItem('alcove-search-mode') as 'text' | 'ai') || 'text',
  );
  const isPhone = useIsPhone();
  const searchKey = JSON.stringify([workspaceScope, searchMode, query.trim()]);
  const [aiAnswer, setAiAnswer] = useState<{ key: string; hits: Set<string>; failed?: boolean } | null>(null);
  const aiHits = aiAnswer?.key === searchKey ? aiAnswer.hits : null;
  const semantic = searchMode === 'ai' && query.trim().length >= 3;
  const [aiSearching, setAiSearching] = useState(false);
  useEffect(() => {
    localStorage.setItem('alcove-search-mode', searchMode);
  }, [searchMode]);
  // Debounced semantic search — l'embed + KNN prend ~200-500 ms, on ne
  // veut pas déclencher à chaque keystroke ; 350 ms est le sweet spot
  // où le résultat arrive juste après la pause de frappe.
  useEffect(() => {
    if (searchMode !== 'ai' || query.trim().length < 3) {
      setAiAnswer(null);
      setAiSearching(false);
      return;
    }
    const q = query.trim();
    let cancelled = false;
    setAiSearching(true);
    const handle = setTimeout(async () => {
      try {
        const { searchRag } = await import('../lib/rag');
        const results = await searchRag(q, 30, { workspaceId: workspaceScope });
        if (!cancelled) setAiAnswer({ key: searchKey, hits: new Set(results.map(r => r.pad_id)) });
      } catch {
        if (cancelled) return;
        setAiAnswer({ key: searchKey, hits: new Set(), failed: true });
        toast({ message: t('dashboard.aiSearchError'), tone: 'error' });
      } finally {
        if (!cancelled) setAiSearching(false);
      }
    }, 350);
    return () => { cancelled = true; clearTimeout(handle); };
  }, [query, searchMode, workspaceScope, searchKey]);

  // Text mode = titles (instant, local) + full text (debounced, the same
  // workspace-scoped /api/v1/search endpoint Cmd+K uses, so no new
  // unscoped path and no cross-workspace/user leak). Before this the
  // dashboard filtered titles only: a word living in a note's body gave
  // a false "no results" (friction audit 2026-12-17). Stale answers are
  // dropped twice over: AbortController cancels the request, and the
  // request id ignores anything that still resolves late. Limit 100 is
  // the endpoint cap; title matches stay uncapped and instant, so a
  // huge vault never waits on this to show its title hits.
  // Hits are tagged with the query they answer: a previous query's
  // hits must never widen the current query's results.
  const [contentAnswer, setContentAnswer] = useState<
    { key: string; hits: Map<string, ContentHit> } | null
  >(null);
  const contentHits = contentAnswer && contentAnswer.key === searchKey
    ? contentAnswer.hits
    : null;
  const [contentSearching, setContentSearching] = useState(false);
  const [contentError, setContentError] = useState(false);
  const contentRequestRef = useRef(0);
  useEffect(() => {
    const q = query.trim();
    const requestId = ++contentRequestRef.current;
    if (searchMode !== 'text' || q.length < 2) {
      setContentAnswer(null);
      setContentSearching(false);
      setContentError(false);
      return;
    }
    setContentSearching(true);
    setContentError(false);
    const controller = new AbortController();
    const handle = setTimeout(() => {
      apiV1.search(q, 100, workspaceScope, { signal: controller.signal, retries: 0 })
        .then(results => {
          if (requestId === contentRequestRef.current) {
            setContentAnswer({ key: searchKey, hits: contentHitsByPad(results) });
          }
        })
        .catch(error => {
          if (requestId !== contentRequestRef.current) return;
          if ((error as { name?: string })?.name === 'AbortError') return;
          // Title results stay visible; the empty state says the
          // content search is unavailable instead of lying "no results".
          setContentAnswer({ key: searchKey, hits: new Map() });
          setContentError(true);
        })
        .finally(() => {
          if (requestId === contentRequestRef.current) setContentSearching(false);
        });
    }, 250);
    return () => {
      clearTimeout(handle);
      controller.abort();
    };
  }, [query, searchMode, workspaceScope, searchKey]);

  useEffect(() => {
    // No autofocus on phones: it pops the virtual keyboard over the
    // library before the user has seen a single pad (issue #117).
    if (window.innerWidth >= 768) searchRef.current?.focus();
  }, []);

  useEffect(() => {
    setActiveView(initialView === 'templates' ? 'templates' : 'pads');
    if (initialView === 'favorites') setStatusFilter('saved');
    else if (statusFilter === 'saved') setStatusFilter('all');
  // statusFilter is deliberately excluded: navigation is the source of truth here.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialView]);

  // Close on Escape. The dashboard unmounts, so hand focus to the
  // visible Accueil nav button instead of dropping it on <body>
  // (issue #33); sidebar rail, expanded sidebar and phone bottom
  // bar each expose one, CSS hides the others.
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      const homes = Array.from(
        document.querySelectorAll<HTMLElement>('[data-focus-return="home"]'),
      );
      const home = homes.find(el => el.getClientRects().length > 0) ?? homes[0];
      onClose();
      home?.focus();
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [onClose]);


  // ── Pinned saved views (#541) ──
  // One load per dashboard mount; mutations (create/pin/delete) patch
  // this local copy optimistically instead of refetching. Reopening a
  // view never replays stored results -- it only sets the same filter
  // state below, which re-runs the normal paginated query.
  useEffect(() => {
    let cancelled = false;
    listSavedViews()
      .then(({ views, maxViews }) => {
        if (cancelled) return;
        setSavedViews(views);
        setSavedViewsMax(maxViews);
      })
      .catch(() => { if (!cancelled) setSavedViews(prev => prev ?? []); });
    return () => { cancelled = true; };
  }, []);

  const currentSavedViewFilters: SavedViewFilters = {
    ...(workspaceScope ? { workspace_id: workspaceScope } : {}),
    ...(folderFilter !== 'all' ? { folder: folderFilter } : {}),
    ...(typeFilter !== 'all' ? { pad_type: typeFilter } : {}),
    ...(activeTag ? { tag: activeTag } : {}),
    ...(statusFilter !== 'all' ? { status: statusFilter } : {}),
    ...(verificationFilter !== 'all' ? { verification: verificationFilter } : {}),
    ...(query.trim() ? { title_query: query.trim() } : {}),
    sort: sortKey,
  };
  const hasRefinedFilters = Object.keys(currentSavedViewFilters).length > 1;
  const pinnedViews = (savedViews ?? []).filter(view => view.pinned);
  const atSavedViewsCap = (savedViews?.length ?? 0) >= savedViewsMax;

  const applySavedView = (view: SavedView) => {
    const f = view.filters;
    setWorkspaceScope(f.workspace_id ?? null);
    setFolderFilter(f.folder ?? 'all');
    setTypeFilter(f.pad_type ?? 'all');
    setActiveTag(f.tag ?? null);
    setStatusFilter((f.status as StatusFilter) ?? 'all');
    setVerificationFilter((f.verification as VerificationFilter) ?? 'all');
    setSearchMode('text');
    setQuery(f.title_query ?? '');
    if (f.sort) setSortKey(f.sort as SortKey);
    setSavedViewsOpen(false);
  };

  const saveCurrentAsView = async () => {
    const name = savedViewName.trim();
    if (!name || savedViewBusy || atSavedViewsCap) return;
    setSavedViewBusy(true); setSavedViewError('');
    try {
      const view = await createSavedView(name, currentSavedViewFilters, true);
      setSavedViews(previous => [...(previous ?? []), view]);
      setSavedViewName('');
      toast({ message: t('savedViews.created', { name: view.name }) });
    } catch (cause) {
      setSavedViewError(savedViewErrorMessage(cause, t('savedViews.createFailed')));
    } finally { setSavedViewBusy(false); }
  };

  const toggleViewPinned = async (view: SavedView) => {
    setSavedViewBusy(true); setSavedViewError('');
    try {
      const updated = await updateSavedView(view.id, { pinned: !view.pinned });
      setSavedViews(previous => (previous ?? []).map(row => row.id === view.id ? updated : row));
    } catch (cause) {
      setSavedViewError(savedViewErrorMessage(cause, t('savedViews.updateFailed')));
    } finally { setSavedViewBusy(false); }
  };

  const removeSavedView = async (view: SavedView) => {
    const ok = await confirm({
      title: t('savedViews.deleteConfirmTitle', { name: view.name }),
      message: t('savedViews.deleteConfirmBody'),
      confirmLabel: t('savedViews.deleteAction', { name: view.name }),
      danger: true,
    });
    if (!ok) return;
    setSavedViewBusy(true); setSavedViewError('');
    try {
      await deleteSavedView(view.id);
      setSavedViews(previous => (previous ?? []).filter(row => row.id !== view.id));
    } catch (cause) {
      setSavedViewError(savedViewErrorMessage(cause, t('savedViews.deleteFailed')));
    } finally { setSavedViewBusy(false); }
  };

  // ── Server-paginated library (boot paginé 2026-12-20) ──
  // Sort, type/folder/tag/status filters and the title search are
  // evaluated in SQL over keyset pages of 150; the whole library
  // never reaches the browser. Text search merges the title page
  // with summaries for the full-text hit ids (title matches lead,
  // as before); AI search pages exactly its hit ids. Counters,
  // tag chips and the folder list come from the aggregated
  // library summary. The shell-known tabs overlay the page so an
  // optimistic rename/tag/folder move shows before the refetch,
  // and are the offline fallback while no page has landed.
  const summary = useLibrarySummary(workspaceScope, activeView === 'pads');
  const filterParams = {
    workspaceId: workspaceScope,
    folder: folderFilter === 'all' ? null : folderFilter,
    padType: typeFilter === 'all' ? null : typeFilter,
    tag: activeTag,
    status: statusFilter === 'all' ? null : statusFilter,
    verification: verificationFilter === 'all' ? null : verificationFilter,
    sort: sortKey,
  } as const;
  const aiIds = searchMode === 'ai' && aiHits ? [...aiHits] : null;
  const page = usePadLibraryPage(
    aiIds
      ? { ...filterParams, ids: aiIds, limit: 150, withTotal: true }
      : {
          ...filterParams,
          titleQuery: query.trim() || null,
          limit: 150,
          withTotal: true,
        },
    activeView === 'pads' && (!semantic || !!aiHits?.size),
  );
  // Full-text hit summaries, with the same SQL filters, merged
  // after the title matches below.
  const [bodyPage, setBodyPage] = useState<{ key: string; items: Tab[]; failed?: boolean } | null>(null);
  const contentHitIds = contentHits ? [...contentHits.keys()] : [];
  const contentKey = contentHitIds.join(',');
  const filterKey = JSON.stringify(filterParams);
  const bodyKey = JSON.stringify([searchKey, contentKey, filterKey]);
  const contentTabs = bodyPage?.key === bodyKey ? bodyPage.items : [];
  useEffect(() => {
    if (!contentKey) {
      setBodyPage(null);
      return;
    }
    let cancelled = false;
    fetchPadPage({
      ...JSON.parse(filterKey),
      ids: contentKey.split(','),
      limit: 200,
    })
      .then(result => { if (!cancelled) setBodyPage({ key: bodyKey, items: result.items }); })
      .catch(() => { if (!cancelled) setBodyPage({ key: bodyKey, items: [], failed: true }); });
    return () => { cancelled = true; };
  }, [contentKey, filterKey, bodyKey]);

  const fallbackTabs = workspaceScope
    ? tabs.filter(tab => !tab.workspaceId || tab.workspaceId === workspaceScope)
    : tabs;
  const pageItems = page.items ? overlayKnownTabs(page.items, tabs) : null;
  const matchesClientFilters = (tab: Tab) =>
    (typeFilter === 'all' || (tab.padType || 'canvas') === typeFilter)
    && (folderFilter === 'all' || (folderFilter === '__none' ? !tab.folder : tab.folder === folderFilter))
    && (!activeTag || (tab.tags || []).includes(activeTag))
    && (statusFilter !== 'saved' || (tab.tags || []).includes('read-later'))
    && (verificationFilter === 'all' || tab.verification?.status === verificationFilter);
  // A retained page can belong to a previous query, including after failure.
  const filtered = (pageItems ?? fallbackTabs).filter(tab =>
    matchesClientFilters(tab) && (!query.trim() || (semantic
      ? aiHits?.has(tab.id)
      : pageItems ? titleMatchesQuery(tab.title, query) : matchesTextQuery(tab, query, contentHits))));
  const searchPending = semantic ? !aiHits : contentSearching || (!!contentKey && bodyPage?.key !== bodyKey);
  const searchFailed = semantic ? aiAnswer?.key === searchKey && aiAnswer.failed
    : contentError || (bodyPage?.key === bodyKey && bodyPage.failed);
  // While text-searching, title matches lead (they are the obvious
  // hits); content-only hits follow in the chosen sort order.
  const ranked = searchMode === 'text' && query.trim() && pageItems
    ? [
        ...filtered,
        ...overlayKnownTabs(contentTabs, tabs).filter(
          tab => matchesClientFilters(tab) && !filtered.some(shown => shown.id === tab.id),
        ),
      ]
    : filtered;
  const resultTotal = pageItems && !(query.trim() && (page.isLoading || filtered.length !== pageItems.length))
    ? Math.max(page.total ?? ranked.length, ranked.length)
    : ranked.length;

  const tagList = summary
    ? summary.tags.map(entry => entry.tag).filter(tag => tag !== 'read-later').sort(compareText)
    : allTags(tabs);
  const folderList = Array.from(new Set([
    ...folders,
    ...(summary
      ? summary.folders.map(entry => entry.folder).filter(Boolean) as string[]
      : tabs.map(tab => tab.folder).filter(Boolean) as string[]),
  ])).sort();
  // Resume row: saved-and-ready first, then recent ready, three
  // cards -- two bounded server pages instead of a library scan.
  const resumeVisible = !query && typeFilter === 'all' && folderFilter === 'all'
    && statusFilter === 'all' && verificationFilter === 'all' && !activeTag;
  const resumeSaved = usePadLibraryPage(
    { workspaceId: workspaceScope, tag: 'read-later', status: 'ready', sort: 'updated', limit: 3 },
    activeView === 'pads' && resumeVisible,
  );
  const resumeRecent = usePadLibraryPage(
    { workspaceId: workspaceScope, status: 'ready', sort: 'updated', limit: 3 },
    activeView === 'pads' && resumeVisible,
  );
  const resumeTabs = (() => {
    const merged: Tab[] = [];
    for (const tab of overlayKnownTabs(
      [...(resumeSaved.items ?? []), ...(resumeRecent.items ?? [])], tabs,
    )) {
      if (!merged.some(shown => shown.id === tab.id)) merged.push(tab);
      if (merged.length >= 3) break;
    }
    return merged;
  })();

  const handleSelect = (id: string, tab?: Tab) => {
    onSelectPad(id, tab);
    onClose();
  };

  const formatDate = (iso: string) => {
    const d = new Date(iso);
    return d.toLocaleDateString(i18n.language, { day: '2-digit', month: 'short', year: 'numeric' });
  };

  /** Label de section pour une date : "Aujourd'hui" / "Hier" / date longue.
   *  L'année n'apparaît que si elle diffère de l'année courante — on garde
   *  les titres courts pour l'année en cours (le cas majoritaire). */
  const sectionLabel = (iso: string): string => {
    const d = new Date(iso + 'T00:00:00');
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const y = new Date(today); y.setDate(y.getDate() - 1);
    if (d.getTime() === today.getTime()) return t('dashboard.today');
    if (d.getTime() === y.getTime()) return t('dashboard.yesterday');
    const sameYear = d.getFullYear() === today.getFullYear();
    return d.toLocaleDateString(i18n.language, sameYear
      ? { weekday: 'long', day: 'numeric', month: 'long' }
      : { day: 'numeric', month: 'long', year: 'numeric' });
  };

  /** Regroupe la liste filtrée par jour (YYYY-MM-DD extrait du champ de tri
   *  actif). Retourne un tableau d'entrées [dateISO, tabs[]] ordonnées par
   *  date décroissante — la même que la sort actuelle. Skipé pour les tris
   *  name/type (le grouping par date n'a alors aucun sens). */
  // Offline fallback (no server page yet): known tabs are bounded
  // by the shell, but still render one page at a time.
  const [fallbackVisible, setFallbackVisible] = useState(150);
  useEffect(() => { setFallbackVisible(150); }, [filterKey]);
  const visibleRanked = pageItems ? ranked : ranked.slice(0, fallbackVisible);

  // Bounded previews (2026-12-19, boot paginé 2026-12-20): fetch
  // excerpts/covers/summaries only for the cards actually rendered
  // (loaded page + resume row), never the whole library. The
  // empty/ready filter and resume row are server-side now, so the
  // global empty_all id list (O(empty pads) at every boot) is gone;
  // ``empty`` here only marks the requested cards.
  const desiredPreviewIds = Array.from(new Set([
    ...visibleRanked.map(tab => tab.id),
    ...(resumeVisible ? resumeTabs.map(tab => tab.id) : []),
  ]));
  const desiredPreviewKey = desiredPreviewIds.join(',');
  const previewsEpoch = `${workspaceScope ?? ''}`;
  const fetchedPreviewsRef = useRef<{ epoch: string; ids: Set<string>; emptyLoaded: boolean }>(
    { epoch: '', ids: new Set(), emptyLoaded: false },
  );
  useEffect(() => {
    if (activeView !== 'pads' || (isLoadingTabs && !pageItems)) return;
    if (fetchedPreviewsRef.current.epoch !== previewsEpoch) {
      setBanners({});
      setEditor(undefined);
      fetchedPreviewsRef.current = { epoch: previewsEpoch, ids: new Set(), emptyLoaded: false };
    }
    const fetched = fetchedPreviewsRef.current;
    const missing = desiredPreviewIds.filter(id => !fetched.ids.has(id));
    if (missing.length === 0) return;
    // Mark in flight so a re-render never duplicates the request;
    // unmarked on failure so the next rendered-set change retries.
    missing.forEach(id => fetched.ids.add(id));
    const chunks: string[][] = [];
    for (let i = 0; i < missing.length; i += PREVIEWS_PAGE_IDS) {
      chunks.push(missing.slice(i, i + PREVIEWS_PAGE_IDS));
    }
    if (chunks.length === 0) chunks.push([]);
    // No cancellation on desired-set change: pages/resume landing
    // in sequence widen the set while earlier chunks are in
    // flight, and cancelling them (ids already marked fetched)
    // left most cards without previews. Merges are idempotent;
    // the epoch check below drops stale-workspace results.
    (async () => {
      try {
        await Promise.all(chunks.map(async (chunk, index) => {
          const params = new URLSearchParams({ ids: chunk.join(',') });
          const response = await apiFetch(
            withWorkspaceScope(`/api/pad/previews?${params.toString()}`, workspaceScope),
            { credentials: 'include' },
          );
          if (!response.ok) throw new Error(String(response.status));
          const data = await response.json();
          // A workspace/count change superseded this epoch meanwhile:
          // its own effect refetches, stale merges must not pollute.
          if (fetchedPreviewsRef.current.epoch !== previewsEpoch) return;
          const nextPreviews: Record<string, string> = {};
          Object.entries(data.previews || {}).forEach(([id, value]) => {
            nextPreviews[id] = cleanCardPreview(value);
          });
          setPreviews(prev => ({ ...prev, ...nextPreviews }));
          setSummaries(prev => ({ ...prev, ...(data.summaries || {}) }));
          if (data.banners) setBanners(prev => ({ ...data.banners, ...prev }));
          setContentImages(prev => ({ ...prev, ...(data.images || {}) }));
          setEmptyPadIds(prev => {
            const next = new Set(prev);
            chunk.forEach(id => next.delete(id));
            (data.empty || []).forEach((id: string) => next.add(id));
            return next;
          });
        }));
      } catch {
        if (fetchedPreviewsRef.current.epoch === previewsEpoch) {
          missing.forEach(id => fetched.ids.delete(id));
        }
        // Offline, previews are simply absent (never cached): the offline
        // banner already says so, an error toast on top is just noise.
        if (navigator.onLine) toast({ message: t('dashboard.previewsError'), tone: 'error' });
      } finally {
        setPreviewsLoading(false);
      }
    })();
  // desiredPreviewIds is captured through its key; t/toast are stable
  // enough for an error path, as in the former whole-library effect.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  // pageItems is a fresh array per render (overlay); the desired
  // ids key is the real trigger -- depending on pageItems here
  // cancelled the in-flight previews fetch on every render.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [desiredPreviewKey, previewsEpoch, activeView, isLoadingTabs]);
  const groupedByDate = (): [string, Tab[]][] => {
    const dateField = (t: Tab) => (sortKey === 'created' ? t.createdAt : t.updatedAt);
    const map = new Map<string, Tab[]>();
    for (const tab of visibleRanked) {
      const iso = dateField(tab).slice(0, 10);
      if (!map.has(iso)) map.set(iso, []);
      map.get(iso)!.push(tab);
    }
    return Array.from(map.entries());
  };
  // Date sections make no sense mid-search (title hits lead): flat grid.
  const useDateGrouping = (sortKey === 'updated' || sortKey === 'created') && !query.trim();

  /** Texte du fallback sans image (façon Recall) : extrait du contenu
   *  ou résumé structuré déjà chargé, borné, zéro requête extra.
   *  Purement visuel, aria-hidden sur la zone : le titre et la méta
   *  portent l'info pour les lecteurs d'écran. */
  const fallbackTextFor = (tab: Tab): string => {
    if (tab.padType === 'document' || !tab.padType) return previews[tab.id] || '';
    const summary = summaries[tab.id];
    if (!summary) return '';
    switch (summary.kind) {
      case 'kanban':
        return summary.columns.map(col => [col.title, ...col.cards].join(' · ')).join('  ');
      case 'gantt':
        return summary.tasks.map(task => task.start && task.end ? `${task.name} ${task.start} → ${task.end}` : task.name).join(' · ');
      case 'canvas':
        return summary.labels.join(' · ');
      case 'latex':
        return summary.lines.join(' ');
      case 'database':
        return [summary.columns.join(' · '), ...summary.rows.map(row => row.join(' · '))].join('  ');
      default:
        return '';
    }
  };

  const emptyHintKey = (padType?: string): string => {
    switch (padType) {
      case 'kanban': return 'dashboard.emptyKanbanHint';
      case 'gantt': return 'dashboard.emptyGanttHint';
      case 'latex': return 'dashboard.emptyLatexHint';
      case 'database': return 'dashboard.emptyDatabaseHint';
      case 'document': return 'dashboard.emptyDocumentHint';
      default: return 'dashboard.emptyCanvasHint';
    }
  };

  /** Compteur de contenu réel pour la ligne méta (« 12 cartes · date »). */
  const summaryCount = (tab: Tab): string => {
    const summary = summaries[tab.id];
    if (!summary || !('total' in summary)) return '';
    const key = {
      kanban: 'dashboard.previewCards',
      gantt: 'dashboard.previewTasks',
      canvas: 'dashboard.previewElements',
      database: 'dashboard.previewRows',
    }[summary.kind];
    return key ? t(key, { count: summary.total }) : '';
  };

  // Rendered cards in DOM order (resume row, then date sections or
  // the flat search grid): the single source for roving tabindex,
  // arrow targets and focus restore. Only rendered cards are
  // reachable; the next server page joins once "show more" loads it.
  const resumeRendered = resumeVisible && resumeTabs.length > 0;
  const mainRenderedTabs = useDateGrouping
    ? (filtered.length > 0 ? visibleRanked : [])
    : visibleRanked;
  const cardKeys = [
    ...(resumeRendered ? resumeTabs.map(tab => `resume:${tab.id}`) : []),
    ...mainRenderedTabs.map(tab => `main:${tab.id}`),
  ];
  const cardKeysKey = cardKeys.join('|');
  const effectiveRovingKey = rovingCardKey && cardKeys.includes(rovingCardKey)
    ? rovingCardKey
    : cardKeys.find(key => key.endsWith(`:${selectedTabId}`)) ?? cardKeys[0] ?? null;

  // Track whether focus lives in the library: if the focused card
  // leaves the rendered set (tag filter from the resume row, search
  // narrowing, page change) focus falls to <body> on unmount; land
  // on the same pad's remaining card, else the card that took its
  // place, else the search field when the grid empties. Focus that
  // deliberately moved to the controls is never stolen back.
  useEffect(() => {
    const onFocusIn = (e: FocusEvent) => {
      focusInLibraryRef.current = Boolean(
        libraryRef.current?.contains(e.target as Node),
      );
    };
    document.addEventListener('focusin', onFocusIn);
    return () => document.removeEventListener('focusin', onFocusIn);
  }, []);
  useEffect(() => {
    const last = lastCardFocusRef.current;
    if (!last || !focusInLibraryRef.current) return;
    if (cardKeys.includes(last.key)) return;
    if (document.activeElement !== document.body) return;
    if (cardKeys.length === 0) {
      lastCardFocusRef.current = null;
      searchRef.current?.focus();
      return;
    }
    const padId = last.key.slice(last.key.indexOf(':') + 1);
    const samePad = cardKeys.findIndex(key => key.endsWith(`:${padId}`));
    const index = samePad >= 0 ? samePad : Math.min(last.index, cardKeys.length - 1);
    const cards = libraryRef.current?.querySelectorAll<HTMLElement>('.dashboard__card-open');
    setRovingCardKey(cardKeys[index]!);
    cards?.[index]?.focus();
  // cardKeys is captured through its joined key.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cardKeysKey]);

  const onLibraryFocusCapture = (e: React.FocusEvent) => {
    const card = (e.target as HTMLElement).closest('.dashboard__card');
    if (!card) return;
    const cards = Array.from(
      libraryRef.current?.querySelectorAll<HTMLElement>('.dashboard__card-open') ?? [],
    );
    const index = cards.findIndex(c => c.closest('.dashboard__card') === card);
    if (index < 0 || !cardKeys[index]) return;
    setRovingCardKey(cardKeys[index]!);
    lastCardFocusRef.current = { key: cardKeys[index]!, index };
  };

  const onLibraryKeyDown = (e: React.KeyboardEvent) => {
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(e.key)) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const card = (e.target as HTMLElement).closest('.dashboard__card');
    if (!card) return; // digest / show-more keep native arrows
    const cards = Array.from(
      libraryRef.current?.querySelectorAll<HTMLElement>('.dashboard__card-open') ?? [],
    );
    const index = cards.findIndex(c => c.closest('.dashboard__card') === card);
    if (index < 0 || cards.length === 0) return;
    let next = index;
    if (e.key === 'ArrowLeft') next = index - 1;
    else if (e.key === 'ArrowRight') next = index + 1;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = cards.length - 1;
    else {
      // Up/Down: nearest row in real layout geometry, closest column
      // centre — resume row, date sections and the flat search grid
      // stack with different column counts, so nothing is hard-coded.
      // Degenerate geometry (jsdom) falls back to the grid's computed
      // columns, one column in list layout.
      const dir = e.key === 'ArrowDown' ? 1 : -1;
      const rects = cards.map(c => c.getBoundingClientRect());
      const cur = rects[index]!;
      const curCx = cur.left + cur.width / 2;
      const candidates = rects
        .map((r, i) => ({ r, i }))
        .filter(({ r }) => dir > 0 ? r.top > cur.top + 4 : r.top < cur.top - 4);
      if (candidates.length > 0 && cur.height > 0) {
        const rowTop = dir > 0
          ? Math.min(...candidates.map(c => c.r.top))
          : Math.max(...candidates.map(c => c.r.top));
        const row = candidates.filter(c => Math.abs(c.r.top - rowTop) <= 8);
        next = row.reduce((best, c) =>
          Math.abs(c.r.left + c.r.width / 2 - curCx) < Math.abs(rects[best]!.left + rects[best]!.width / 2 - curCx) ? c.i : best,
        row[0]!.i);
      } else {
        const grid = card.closest('.dashboard__grid');
        const template = grid ? getComputedStyle(grid).gridTemplateColumns : '';
        const repeat = /^repeat\((\d+),/.exec(template);
        const cols = grid?.classList.contains('dashboard__grid--list')
          ? 1
          : repeat
            ? Number(repeat[1])
            : template.split(' ').filter(tok => /^-?[\d.]+(px|fr|%)$/.test(tok)).length;
        next = index + dir * (cols > 0 ? cols : 1);
      }
    }
    e.preventDefault();
    if (next !== index && next >= 0 && next < cards.length) {
      if (cardKeys[next]) setRovingCardKey(cardKeys[next]!);
      cards[next]!.focus();
      cards[next]!.scrollIntoView?.({ block: 'nearest' });
    }
  };

  /** Rendu d'une carte de pad, compacte : miniature du contenu réel
   *  (ou cover image quand le pad en a une), titre sans-serif, méta
   *  compteur + date. Le type figure dans la méta. */
  const renderCard = (tab: Tab, zone: 'resume' | 'main' = 'main') => {
    const typeLabel = (typeLabels as Record<string, string>)[tab.padType || 'canvas']
      || (tab.padType || 'canvas');
    let sourceHost = '';
    if (tab.sourceUrl) {
      try { sourceHost = new URL(tab.sourceUrl).hostname.replace(/^www\./, ''); } catch {}
    }
    const fav = sourceHost ? `https://www.google.com/s2/favicons?domain=${sourceHost}&sz=32` : '';
    const banner = banners[tab.id];
    const coverUrl = coverFor(banner, contentImages[tab.id], tab.thumbnailUrl);
    const isEmpty = emptyPadIds.has(tab.id);
    const fallbackText = fallbackTextFor(tab) || (isEmpty ? t(emptyHintKey(tab.padType)) : '');
    const count = summaryCount(tab);
    return (
      <div
        key={tab.id}
        className={`dashboard__card dashboard__card--${tab.padType || 'canvas'} ${selectedTabId === tab.id ? 'active' : ''} ${tab.isScratch ? 'scratch' : ''} ${isEmpty ? 'empty' : ''}`}
        onPointerEnter={() => prefetchPadEditor(tab.padType)}
        onFocusCapture={() => prefetchPadEditor(tab.padType)}
      >
        {/* Stretched open button: the card itself is not a <button>, so the
            tag filters inside can be real buttons instead of interactive
            elements nested in a button (invalid, unreliable in SRs). */}
        <button
          type="button"
          className="dashboard__card-open"
          tabIndex={`${zone}:${tab.id}` === effectiveRovingKey ? 0 : -1}
          aria-label={t('dashboard.openPad', { title: tab.title })}
          aria-current={selectedTabId === tab.id ? 'true' : undefined}
          onClick={() => handleSelect(tab.id, tab)}
        />
        <div className="dashboard__card-thumb" aria-hidden="true">
          <PadBanner id={tab.id} title={tab.title} banner={banner} url={coverUrl}
            text={fallbackText} fallback={cardFallback} />
          {tab.isScratch && <Badge tone="accent" className="dashboard__card-scratch">{t('dashboard.scratchBadge')}</Badge>}
          {(tab.tags || []).includes('read-later') && <span className="dashboard__card-saved" title={t('dashboard.savedBadgeTitle')}><Bookmark size={13} fill="currentColor" /></span>}
        </div>
        {bannerEditing && banner?.can_edit && (
          <button type="button" className="dashboard__banner-edit" aria-label={`${t('banner.edit')} — ${tab.title}`}
            aria-haspopup="menu" onClick={event => {
              event.stopPropagation();
              const rect = event.currentTarget.getBoundingClientRect();
              setEditor({ tab, x: rect.right - 296, y: rect.bottom });
            }}>
            <ImagePlus size={17} aria-hidden="true" />
          </button>
        )}
        <div className="dashboard__card-body">
          {(sourceHost || hasProvenance(tab)) && (
            <div className="dashboard__card-source">
              {fav && (
                <img
                  className="dashboard__card-source-fav"
                  src={fav}
                  alt=""
                  loading="lazy"
                  referrerPolicy="no-referrer"
                  onError={(e) => { (e.currentTarget as HTMLImageElement).style.visibility = 'hidden'; }}
                />
              )}
              {hasProvenance(tab) ? (
                <ProvenanceLine
                  sourceUrl={tab.sourceUrl}
                  sourceType={tab.sourceType}
                  sourceAuthor={tab.sourceAuthor}
                  sourceTransform={tab.sourceTransform}
                  ingestedAt={tab.ingestedAt}
                  createdVia={tab.createdVia}
                />
              ) : (
                <span className="dashboard__card-source-host">{sourceHost}</span>
              )}
            </div>
          )}
          {tab.verification && (
            <div className="dashboard__card-verification">
              <VerificationBadge verification={tab.verification} />
            </div>
          )}
          <div className="dashboard__card-title">
            {searchMode === 'text' && query.trim()
              ? highlightParts(tab.title, query).map((part, i) =>
                  part.match
                    ? <mark key={i} className="dashboard__mark">{part.text}</mark>
                    : <span key={i}>{part.text}</span>)
              : tab.title}
          </div>
          {searchMode === 'text' && query.trim() && contentHits?.get(tab.id)?.excerpt && (
            <div className="dashboard__card-excerpt">
              <span className="dashboard__card-excerpt-label">
                {t('dashboard.contentMatch')}
                {(contentHits.get(tab.id)?.matchCount ?? 0) > 1
                  ? ` · ${t('search.matches', { count: contentHits.get(tab.id)!.matchCount })}`
                  : ''}
              </span>
              <span className="dashboard__card-excerpt-text">
                {highlightParts(contentHits.get(tab.id)!.excerpt, query).map((part, i) =>
                  part.match
                    ? <mark key={i} className="dashboard__mark">{part.text}</mark>
                    : <span key={i}>{part.text}</span>)}
              </span>
            </div>
          )}
          {(tab.tags || []).some(tag => tag !== 'read-later') && (
            <div className="dashboard__card-tags">
              {(tab.tags || []).filter(tag => tag !== 'read-later').slice(0, 4).map(tag => (
                <button
                  type="button"
                  key={tag}
                  className="dashboard__card-tag"
                  tabIndex={`${zone}:${tab.id}` === effectiveRovingKey ? 0 : -1}
                  onClick={() => setActiveTag(t => t === tag ? null : tag)}
                  aria-pressed={activeTag === tag}
                  aria-label={t('dashboard.filterByTag', { tag })}
                  title={t('dashboard.filterByTag', { tag })}
                >{tag}</button>
              ))}
            </div>
          )}
          <div className="dashboard__card-meta">{typeLabel} · {count ? `${count} · ` : ''}{formatDate(tab.updatedAt)}</div>
        </div>
      </div>
    );
  };

  const activeBanner = editor && banners[editor.tab.id];
  return (
    <div className="dashboard-overlay" style={{ left: leftOffset }}>
      {bannerEditing && editor && activeBanner?.can_edit && (
        <BannerMenu id={editor.tab.id} title={editor.tab.title} banner={activeBanner} x={editor.x} y={editor.y}
          onClose={() => setEditor(undefined)} />
      )}
      <div className="dashboard" role="region" aria-labelledby="dashboard-title">
        {/* Header */}
        <div className="dashboard__header">
          <h1 className="dashboard__title" id="dashboard-title">
            <span className="dashboard__brand-mark" aria-hidden="true"><LinkIcon size={17} /></span>
            <span>
              <strong>Alcove</strong>
              <small>{t('dashboard.tagline')}</small>
            </span>
          </h1>
          <div className="dashboard__actions">
            <div className="dashboard__tabs">
              <Button variant="ghost" size="sm" className={`dashboard__tab-btn ${activeView === 'pads' ? 'active' : ''}`} onClick={() => setActiveView('pads')} aria-pressed={activeView === 'pads'}>
                <Grid2X2 size={14} /> {t('dashboard.pads')}
              </Button>
              <Button variant="ghost" size="sm" className={`dashboard__tab-btn ${activeView === 'templates' ? 'active' : ''}`} onClick={() => setActiveView('templates')} aria-pressed={activeView === 'templates'}>
                <Layers size={14} /> {t('dashboard.templates')}
              </Button>
            </div>
            {onNewCanvas && (
              <Button size="sm" onClick={onNewCanvas} title={t('create.blankDrawingHint')}>
                <PenTool size={14} /> {t('create.blankDrawing')}
              </Button>
            )}
            <Button variant="ghost" size="sm" onClick={onUnifiedAdd} title={t('dashboard.addTitle')}>
              <Plus size={14} /> {t('dashboard.add')}
            </Button>
            <IconButton label={t('dashboard.close')} className="dashboard__close" onClick={onClose}><X size={18} /></IconButton>
          </div>
        </div>

        {/* Templates view */}
        {activeView === 'templates' && (
          <div className="dashboard__templates">
            <div className="dashboard__templates-label">{t('dashboard.newFromTemplate')}</div>
            {onNewCanvas && (
              <Button className="dashboard__blank-drawing" onClick={onNewCanvas}>
                <PenTool size={16} /> {t('create.blankDrawing')} — {t('create.blankDrawingHint')}
              </Button>
            )}
            <TemplateGallery
              onCreateCanvasTemplate={onCreateFromTemplate}
              onCreateDocumentTemplate={onCreateDocumentTemplate}
              onCreateUserTemplate={onCreateUserTemplate}
              onCloneStarterTemplate={onCloneStarterTemplate}
            />
          </div>
        )}

        {/* Search + Sort + Grid */}
        {activeView === 'pads' && (
          <>
            <div className="dashboard__capture">
              <div>
                <strong>{t('dashboard.captureTitle')}</strong>
                <span>{t('dashboard.captureDescription')}</span>
              </div>
              <Button onClick={onUnifiedAdd}><Plus size={16} /> {t('dashboard.addSource')}</Button>
            </div>
            <div className="dashboard__controls">
              <div className="dashboard__search-wrap">
                <Search size={14} className="dashboard__search-icon" />
                {/* Phone (#117): short placeholder, the full one slid under
                    the Texte/IA toggle at 360px; aria-label keeps it full. */}
                <Input
                  ref={searchRef}
                  className="dashboard__search"
                  aria-label={searchMode === 'ai' ? t('search.aiPlaceholder') : t('search.placeholder')}
                  placeholder={searchMode === 'ai'
                    ? t(isPhone ? 'search.aiPlaceholderShort' : 'search.aiPlaceholder')
                    : t(isPhone ? 'search.placeholderShort' : 'search.placeholder')}
                  value={query}
                  onChange={e => setQuery(e.target.value)}
                />
                <div className="dashboard__search-mode" role="tablist" aria-label={t('search.mode')} onKeyDown={tabListKeyDown}>
                  <Button variant="ghost" size="sm"
                    className={`dashboard__search-mode-btn ${searchMode === 'text' ? 'active' : ''}`}
                    onClick={() => setSearchMode('text')}
                    role="tab"
                    aria-selected={searchMode === 'text'}
                    tabIndex={searchMode === 'text' ? 0 : -1}
                    title={t('search.textTooltip')}
                  >{t('search.text')}{contentSearching ? '…' : ''}</Button>
                  <Button variant="ghost" size="sm"
                    className={`dashboard__search-mode-btn ${searchMode === 'ai' ? 'active' : ''}`}
                    onClick={() => setSearchMode('ai')}
                    role="tab"
                    aria-selected={searchMode === 'ai'}
                    tabIndex={searchMode === 'ai' ? 0 : -1}
                    title={t('search.aiTooltip')}
                  >{t('search.ai')}{aiSearching ? '…' : ''}</Button>
                </div>
              </div>
              <div className="dashboard__sort">
                <Select size="sm" value={sortKey} onChange={value => setSortKey(value as SortKey)} aria-label={t('dashboard.sortLabel')} options={[
                  { value: 'updated', label: t('dashboard.sortUpdatedRecent') },
                  { value: 'created', label: t('dashboard.sortCreatedRecent') },
                  { value: 'name', label: t('dashboard.sort.name') },
                  { value: 'type', label: t('dashboard.sort.type') },
                ]} />
                <IconButton size="sm" label={t('dashboard.layoutGrid')} className={layoutMode === 'grid' ? 'active' : ''} onClick={() => setLayoutMode('grid')} aria-pressed={layoutMode === 'grid'}><Grid2X2 size={14} /></IconButton>
                <IconButton size="sm" label={t('dashboard.layoutList')} className={layoutMode === 'list' ? 'active' : ''} onClick={() => setLayoutMode('list')} aria-pressed={layoutMode === 'list'}><List size={14} /></IconButton>
                <IconButton
                  size="sm"
                  label={t('dashboard.filter')}
                  className={`dashboard__filters-toggle${filtersOpen ? ' active' : ''}${(typeFilter !== 'all' || folderFilter !== 'all' || statusFilter !== 'all' || verificationFilter !== 'all' || activeTag) ? ' has-active' : ''}`}
                  onClick={() => setFiltersOpen(v => !v)}
                  aria-expanded={filtersOpen}
                ><SlidersHorizontal size={14} /></IconButton>
              </div>
            </div>
            <div className={`dashboard__filter-zone${filtersOpen ? ' dashboard__filter-zone--open' : ''}`}>
            <div className="dashboard__filters">
              <span><SlidersHorizontal size={13} /> {t('dashboard.filter')}</span>
              <Select size="sm" value={typeFilter} onChange={setTypeFilter} aria-label={t('dashboard.filterTypeLabel')} options={[
                { value: 'all', label: t('dashboard.filterTypeAll') },
                { value: 'document', label: t('dashboard.filterTypeDocuments') },
                { value: 'canvas', label: t('dashboard.typeCanvas') },
                { value: 'kanban', label: t('dashboard.typeKanban') },
                { value: 'gantt', label: t('dashboard.typeGantt') },
                { value: 'latex', label: t('dashboard.typeLatex') },
                { value: 'database', label: t('dashboard.filterTypeDatabases') },
              ]} />
              <Select size="sm" value={folderFilter} onChange={setFolderFilter} aria-label={t('dashboard.filterFolderLabel')} options={[
                { value: 'all', label: t('dashboard.filterFolderAll') },
                { value: '__none', label: t('dashboard.filterFolderNone') },
                ...folderList.map(folder => ({ value: folder, label: folder })),
              ]} />
              <Select size="sm" value={statusFilter} onChange={value => setStatusFilter(value as StatusFilter)} aria-label={t('dashboard.filterStatusLabel')} options={[
                { value: 'all', label: t('dashboard.filterStatusAll') },
                { value: 'ready', label: t('dashboard.filterStatusReady') },
                { value: 'empty', label: t('dashboard.filterStatusEmpty') },
                { value: 'saved', label: t('dashboard.filterStatusSaved') },
              ]} />
              <Select size="sm" value={verificationFilter} onChange={value => setVerificationFilter(value as VerificationFilter)} aria-label={t('verification.filterLabel')} options={[
                { value: 'all', label: t('verification.filterAll') },
                { value: 'verified', label: t('verification.status.verified') },
                { value: 'expired', label: t('verification.status.expired') },
                { value: 'needs_review', label: t('verification.status.needs_review') },
              ]} />
              {(typeFilter !== 'all' || folderFilter !== 'all' || statusFilter !== 'all' || verificationFilter !== 'all' || activeTag) && <Button variant="ghost" size="sm" onClick={() => { setTypeFilter('all'); setFolderFilter('all'); setStatusFilter('all'); setVerificationFilter('all'); setActiveTag(null); }}>{t('dashboard.resetFilters')}</Button>}
              {onOpenFolderCompile && folderFilter !== 'all' && folderFilter !== '__none' && (
                <Button variant="ghost" size="sm" onClick={() => onOpenFolderCompile(folderFilter)}>
                  <FileStack size={14} aria-hidden="true" /> {t('folderCompile.openButton')}
                </Button>
              )}
              <Button
                variant="ghost" size="sm"
                className={`dashboard__saved-views-toggle${pinnedViews.length > 0 ? ' has-active' : ''}`}
                onClick={() => { setSavedViewError(''); setSavedViewsOpen(true); }}
              >
                <Pin size={14} aria-hidden="true" /> {t('savedViews.manageButton')}
              </Button>
            </div>
            {pinnedViews.length > 0 && (
              <div className="dashboard__view-chips" aria-label={t('savedViews.pinnedLabel')}>
                {pinnedViews.map(view => (
                  <Button variant="ghost" size="sm"
                    key={view.id}
                    className="dashboard__view-chip"
                    onClick={() => applySavedView(view)}
                    title={t('savedViews.reopenTitle', { name: view.name })}
                  >
                    <Pin size={12} aria-hidden="true" /> {view.name}
                  </Button>
                ))}
              </div>
            )}
            {tagList.length > 0 && (
              <div className="dashboard__tag-filter">
                <Button variant="ghost" size="sm"
                  className={`dashboard__tag-chip ${!activeTag ? 'active' : ''}`}
                  onClick={() => setActiveTag(null)}
                >{t('sidebar.files')}</Button>
                {(tagsExpanded ? tagList : tagList.slice(0, 12)).map(tag => (
                  <Button variant="ghost" size="sm"
                    key={tag}
                    className={`dashboard__tag-chip ${activeTag === tag ? 'active' : ''}`}
                    onClick={() => setActiveTag(t => t === tag ? null : tag)}
                  >#{tag}</Button>
                ))}
                {tagList.length > 12 && (
                  <Button variant="ghost" size="sm" className="dashboard__tag-chip" onClick={() => setTagsExpanded(v => !v)} aria-expanded={tagsExpanded}>
                    {tagsExpanded ? t('dashboard.tagsCollapse') : `+${tagList.length - 12}`}
                  </Button>
                )}
              </div>
            )}
            </div>
            <div className="visually-hidden" role="status">
              {t('dashboard.resultsCount', { count: resultTotal })}
            </div>
            <div className="dashboard__library" ref={libraryRef} onKeyDown={onLibraryKeyDown} onFocusCapture={onLibraryFocusCapture}>
              {!query && typeFilter === 'all' && folderFilter === 'all' && statusFilter === 'all' && verificationFilter === 'all' && !activeTag && (
                <>
                  <WeeklyDebrief onSelectPad={handleSelect} />
                  <MorningDigest
                    onSelectPad={handleSelect}
                    onOpenFolder={folder => setFolderFilter(folder)}
                    {...(onStartReview ? { onStartReview } : {})}
                  />
                </>
              )}
              {!query && typeFilter === 'all' && folderFilter === 'all' && statusFilter === 'all' && verificationFilter === 'all' && !activeTag && resumeTabs.length > 0 && (
                <section className="dashboard__resume">
                  <div className="dashboard__resume-head"><span><Clock3 size={15} /> {t('dashboard.resumeTitle')}</span><small>{t('dashboard.resumeSubtitle')}</small></div>
                  <div className="dashboard__grid dashboard__grid--resume">{resumeTabs.map(tab => renderCard(tab, 'resume'))}</div>
                </section>
              )}
              {(isLoadingTabs || page.isLoading) && ranked.length === 0 && (
                <div className="dashboard__grid" aria-busy="true">
                  {[0, 1, 2, 3, 4, 5].map(i => <Skeleton key={i} height={168} />)}
                </div>
              )}
              {!isLoadingTabs && !page.isLoading && ranked.length === 0 && (
                workspaceFiltered && !query && (summary?.total ?? resultTotal) === 0 ? (
                  <EmptyState
                    icon={<Layers size={20} />}
                    title={t('workspaces.emptyTitle')}
                    description={t('workspaces.emptyDescription')}
                    action={(
                      <>
                        <Button variant="ghost" size="sm" onClick={onUnifiedAdd}>{t('dashboard.addSource')}</Button>
                        {onShowAllWorkspaces && (
                          <Button variant="ghost" size="sm" onClick={onShowAllWorkspaces}>{t('workspaces.showAll')}</Button>
                        )}
                      </>
                    )}
                  />
                ) : (
                  <EmptyState
                    icon={<Search size={20} />}
                    title={searchPending ? t('search.loading') : searchFailed ? t('command.searchUnavailable') : t('search.noResults')}
                    description={query ? t('dashboard.quotedQuery', { query }) : undefined}
                    action={query ? <Button variant="ghost" size="sm" onClick={() => setQuery('')}>{t('dashboard.clearSearch')}</Button> : undefined}
                  />
                )
              )}
              {filtered.length > 0 && useDateGrouping && groupedByDate().map(([iso, group]) => (
                <section key={iso} className="dashboard__section">
                  <h2 className="dashboard__section-head">
                    <span className="dashboard__section-label">{sectionLabel(iso)}</span>
                    <span className="dashboard__section-count">{group.length}</span>
                  </h2>
                  <div className={`dashboard__grid${layoutMode === 'list' ? ' dashboard__grid--list' : ''}`}>
                    {group.map(tab => renderCard(tab))}
                  </div>
                </section>
              ))}
              {visibleRanked.length > 0 && !useDateGrouping && (
                <div className={`dashboard__grid dashboard__grid--flat${layoutMode === 'list' ? ' dashboard__grid--list' : ''}`}>
                  {visibleRanked.map(tab => renderCard(tab))}
                </div>
              )}
              {(!(query.trim() && (page.isLoading || searchPending || !ranked.length)) && (page.hasMore || (!pageItems && ranked.length > visibleRanked.length))) && (
                <div className="dashboard__show-more">
                  <Button variant="ghost" size="sm" onClick={() => { if (pageItems) void page.loadMore(); else setFallbackVisible(count => count + 150); }} disabled={page.isLoadingMore}>
                    {t('dashboard.showMore', { count: Math.max(0, resultTotal - visibleRanked.length) })}
                  </Button>
                </div>
              )}
            </div>
          </>
        )}
      </div>
      <Dialog
        open={savedViewsOpen}
        onClose={() => setSavedViewsOpen(false)}
        title={t('savedViews.dialogTitle')}
        description={t('savedViews.dialogDescription')}
      >
        <div className="dashboard__saved-views-create">
          <Input
            value={savedViewName}
            maxLength={80}
            placeholder={t('savedViews.namePlaceholder')}
            aria-label={t('savedViews.namePlaceholder')}
            disabled={savedViewBusy || atSavedViewsCap}
            onChange={e => setSavedViewName(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter') void saveCurrentAsView(); }}
          />
          <Button
            size="sm"
            disabled={!savedViewName.trim() || !hasRefinedFilters || savedViewBusy || atSavedViewsCap}
            onClick={() => void saveCurrentAsView()}
          >
            <Pin size={14} aria-hidden="true" /> {t('savedViews.createButton')}
          </Button>
        </div>
        {!hasRefinedFilters && (
          <p className="dashboard__saved-views-hint">{t('savedViews.noFiltersHint')}</p>
        )}
        {atSavedViewsCap && (
          <p role="alert" className="dashboard__saved-views-hint">{t('savedViews.capReached', { max: savedViewsMax })}</p>
        )}
        {savedViewError && <p role="alert" className="dashboard__saved-views-hint">{savedViewError}</p>}
        {savedViews === null ? (
          <p role="status">{t('savedViews.loading')}</p>
        ) : savedViews.length === 0 ? (
          <p>{t('savedViews.empty')}</p>
        ) : (
          <ul className="dashboard__saved-views-list">
            {savedViews.map(view => (
              <li key={view.id} className="dashboard__saved-views-row">
                <button
                  type="button"
                  className="dashboard__saved-views-name"
                  onClick={() => applySavedView(view)}
                >
                  {view.name}
                </button>
                <IconButton
                  size="sm"
                  label={view.pinned ? t('savedViews.unpinAction', { name: view.name }) : t('savedViews.pinAction', { name: view.name })}
                  aria-pressed={view.pinned}
                  disabled={savedViewBusy}
                  onClick={() => void toggleViewPinned(view)}
                >
                  {view.pinned ? <Pin size={14} fill="currentColor" aria-hidden="true" /> : <PinOff size={14} aria-hidden="true" />}
                </IconButton>
                <IconButton
                  size="sm"
                  label={t('savedViews.deleteAction', { name: view.name })}
                  disabled={savedViewBusy}
                  onClick={() => void removeSavedView(view)}
                >
                  <Trash2 size={14} aria-hidden="true" />
                </IconButton>
              </li>
            ))}
          </ul>
        )}
      </Dialog>
    </div>
  );
};

export default Dashboard;
