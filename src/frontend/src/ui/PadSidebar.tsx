import React, { useState, useMemo, useEffect, useRef, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import {
  ChevronLeft,
  ChevronRight,
  FileText,
  PenLine,
  Pin,
  MoreHorizontal,
  Hash,
  FilePlus,
  Bookmark,
  Columns2,
  Bot,
  Columns3,
  GanttChart,
  Table2,
  Keyboard,
  Zap,
  Upload,
  Link2,
  Telescope,
  BookOpen,
  GraduationCap,
  Copy,
  Sigma,
  Trash2,
  X,
  Folder,
  FolderInput,
  ChevronDown,
  FolderPlus,
  Check,
  Home,
  Search,
  MessageCircle,
  Network,
  Plus,
  Palette,
  Share2,
  Pencil,
  Timer,
  User,
  Settings,
  Archive,
  Globe,
  Sparkles,
  Inbox,
} from 'lucide-react';
import { LANGUAGES, normalizeLang, preloadLanguage, setLanguage, type LangCode } from '../i18n';
import { useDueFlashcards } from '../hooks/useDueFlashcards';
import { useMenuKeyboard } from '../hooks/useMenuKeyboard';
import type { BulkDeleteResult, Tab } from '../hooks/usePadTabs';
import TabContextMenu from './TabContextMenu';
import ShareDialog from './ShareDialog';
import AlcoveArch from './AlcoveArch';
import MobileBottomNav from './MobileBottomNav';
import NotificationCenter from './NotificationCenter';
import WorkspaceSwitcher from './WorkspaceSwitcher';
import './PadSidebar.scss';
import { pressable } from '../lib/a11y';
import { beginCreationFlow, recordCreation } from '../lib/creationFunnel';
import { prefetchPadEditor } from '../lib/prefetchPad';
import { buildOwnFolders } from '../lib/ownFolders';
import { compareText, textList, textValue } from '../lib/textValue';
import { Button, IconButton, Input, Dialog, EmptyState, Badge, useConfirm, useToast } from './primitives';
import { fetchPadPage, overlayKnownTabs } from '../lib/padLibrary';
import { useLibrarySummary, usePadLibraryPage } from '../hooks/usePadLibrary';
import { useWorkspaceScope } from '../hooks/useWorkspaceScope';

export type NavDestination = 'home' | 'search' | 'chat' | 'graph' | 'review' | 'favorites' | 'trash' | null;

/** Global destinations, formerly the separate AppRail column. They now live
 *  at the top of the single navigation sidebar (issue #23): labelled rows
 *  when expanded, an icon rail when collapsed. */
export interface SidebarNav {
  active: NavDestination;
  onHome: () => void;
  onSearch: () => void;
  onChat: () => void;
  onGraph: () => void;
  onReview: () => void;
  onFavorites: () => void;
  onTrash?: (() => void) | undefined;
  /** Personal-data surfaces; App omits them signed out and in the demo. */
  onAccount?: (() => void) | undefined;
  onSettings?: (() => void) | undefined;
  onExportZip?: (() => void) | undefined;
  onAdd: () => void;
  onTheme: () => void;
}

interface PadSidebarProps {
  bannerEditing?: boolean;
  nav?: SidebarNav | undefined;
  tabs: Tab[];
  /** #62: tabs narrowed to a workspace; empty list gets a guided state. */
  workspaceFiltered?: boolean | undefined;
  onShowAllWorkspaces?: (() => void) | undefined;
  folders?: string[] | undefined;
  folderPage?: {
    foldersTotal: number;
    foldersCursor: string | null;
    foldersLoading: boolean;
    foldersFailed: boolean;
    loadMoreFolders: () => void;
  };
  selectedTabId: string;
  isAuthenticated: boolean;
  isCreatingPad: boolean;
  currentUserId?: string | undefined;
  onSelectPad: (id: string, tab?: Tab) => void;
  onNewNote: () => Promise<Tab | null | undefined>;
  onNewCanvas: () => Promise<Tab | null | undefined>;
  /** #346: create directly inside a folder, in its home workspace
      (workspaceId undefined = backend active/default, only when the
      folder gives no home away). */
  onNewCanvasInFolder?: ((folder: string, workspaceId?: string | null) => Promise<Tab | null | undefined>) | undefined;
  onNewDocumentInFolder?: ((folder: string, workspaceId?: string | null) => Promise<Tab | null | undefined>) | undefined;
  onNewKanban?: (() => void) | undefined;
  onNewGantt?: (() => void) | undefined;
  onNewDatabase?: (() => void) | undefined;
  onDailyNote: () => void;
  onRename: (args: { padId: string; newName: string }) => void;
  onDelete: (padId: string) => void;
  onDuplicate?: ((padId: string, displayName: string) => void) | undefined;
  /** Awaited bulk delete returning the real outcome; without it the
   * sidebar must not claim success it cannot verify. */
  onDeleteBulk?: ((padIds: string[]) => Promise<BulkDeleteResult>) | undefined;
  onLeaveSharedPad: (padId: string) => void;
  onUpdateSharingPolicy: (args: { padId: string; policy: string }) => void;
  onUpdateTheme: (args: { padId: string; theme: 'light' | 'dark' | null }) => void;
  onUpdateTags?: ((args: { padId: string; tags: string[] }) => void) | undefined;
  onUpdateFolder?: ((args: { padId: string; folder: string | null }) => void) | undefined;
  onCreateFolder?: ((name: string) => Promise<unknown>) | undefined;
  onRenameFolder?: ((folder: string, name: string) => Promise<unknown>) | undefined;
  onDeleteFolder?: ((folder: string) => Promise<{ pads_moved_to_root?: number }>) | undefined;
  collapsed: boolean;
  onToggleCollapse: () => void;
  onTogglePomodoro?: (() => void) | undefined;
  pomodoroActive?: boolean | undefined;
  onToggleSplit?: (() => void) | undefined;
  splitActive?: boolean | undefined;
  onToggleAI?: (() => void) | undefined;
  aiActive?: boolean | undefined;
  onShortcuts?: (() => void) | undefined;
  onQuickCapture?: (() => void) | undefined;
  onImportObsidian?: (() => void) | undefined;
  onAddFromLink?: (() => void) | undefined;
  onSmartResearch?: (() => void) | undefined;
  onFlashcardStudio?: (() => void) | undefined;
  onReviewDashboard?: (() => void) | undefined;
  onLibraryHealth?: (() => void) | undefined;
  onTagControl?: (() => void) | undefined;
  /** #498: opens the per-folder concept graph panel for this folder
      (opt-in, hide gesture, explainable passages). */
  onFolderConcepts?: ((folder: string) => void) | undefined;
  onCaptureInbox?: (() => void) | undefined;
  onNewLatex?: (() => void) | undefined;
}

interface ContextMenuState {
  visible: boolean;
  x: number;
  y: number;
  padId: string;
  padName: string;
}

const PadIcon: React.FC<{ tab: Tab }> = ({ tab }) => {
  if (tab.isScratch) return <Pin size={13} />;
  if (tab.padType === 'document') return <FileText size={13} />;
  if (tab.padType === 'kanban') return <Columns3 size={13} />;
  if (tab.padType === 'gantt') return <GanttChart size={13} />;
  if (tab.padType === 'latex') return <Sigma size={13} />;
  if (tab.padType === 'database') return <Table2 size={13} />;
  return <PenLine size={13} />;
};

const PadSidebar: React.FC<PadSidebarProps> = ({
  bannerEditing = false,
  nav,
  tabs,
  workspaceFiltered = false,
  onShowAllWorkspaces,
  folders = [],
  folderPage,
  selectedTabId,
  isAuthenticated,
  isCreatingPad,
  currentUserId,
  onSelectPad,
  onNewNote,
  onNewCanvas,
  onNewCanvasInFolder,
  onNewDocumentInFolder,
  onRename,
  onDelete,
  onDuplicate,
  onDeleteBulk,
  onLeaveSharedPad,
  onUpdateSharingPolicy,
  onUpdateTheme,
  onUpdateTags,
  onUpdateFolder,
  onCreateFolder,
  onRenameFolder,
  onDeleteFolder,
  collapsed,
  onToggleCollapse,
  onTogglePomodoro,
  pomodoroActive,
  onToggleSplit,
  splitActive,
  onToggleAI,
  aiActive,
  onShortcuts,
  onQuickCapture,
  onImportObsidian,
  onAddFromLink,
  onSmartResearch,
  onFlashcardStudio,
  onReviewDashboard,
  onLibraryHealth,
  onTagControl,
  onFolderConcepts,
  onCaptureInbox,
}) => {
  const { t, i18n } = useTranslation();
  const { toast } = useToast();
  const confirm = useConfirm();
  const [bulkDeleteOpen, setBulkDeleteOpen] = useState(false);
  const [bulkDeleting, setBulkDeleting] = useState(false);
  const [newFolderOpen, setNewFolderOpen] = useState(false);
  const [newFolderName, setNewFolderName] = useState('');
  const [creatingFolder, setCreatingFolder] = useState(false);
  const [folderError, setFolderError] = useState('');
  const [renamingFolder, setRenamingFolder] = useState<string | null>(null);
  const [renameFolderValue, setRenameFolderValue] = useState('');
  const [folderBusy, setFolderBusy] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [activeTag, setActiveTag] = useState<string | null>(null);
  // Server-paginated library (boot paginé 2026-12-20): the file
  // list is one sidebar-ordered cursor page (scratch first, then
  // recency -- the same first page the shell already fetched, so
  // this is a cache hit at boot), counters/tags come from the
  // aggregated summary, and a folder/root "show more" pages that
  // folder server-side. The whole library never reaches the
  // browser; shell-known tabs overlay the page (optimistic edits,
  // selected pad) and are the offline fallback.
  const workspaceScope = useWorkspaceScope();
  const [debouncedQuery, setDebouncedQuery] = useState('');
  useEffect(() => {
    const handle = setTimeout(() => setDebouncedQuery(query.trim()), 200);
    return () => clearTimeout(handle);
  }, [query]);
  const summary = useLibrarySummary(workspaceScope, isAuthenticated && !collapsed);
  const libraryPage = usePadLibraryPage(
    {
      workspaceId: workspaceScope,
      titleQuery: debouncedQuery || null,
      tag: activeTag,
      sort: 'sidebar',
      limit: 200,
    },
    isAuthenticated && !collapsed,
  );
  const readLaterPage = usePadLibraryPage(
    { workspaceId: workspaceScope, tag: 'read-later', sort: 'updated', limit: 50 },
    isAuthenticated && !collapsed,
  );
  // Extra rows loaded by expanding one folder (or the root).
  const [folderExtras, setFolderExtras] = useState<Record<string, Tab[]>>({});
  const [folderCursors, setFolderCursors] = useState<Record<string, string | null>>({});
  const [folderLoading, setFolderLoading] = useState<string | null>(null);
  useEffect(() => {
    // A new filter/workspace invalidates expanded folder pages.
    setFolderExtras({});
    setFolderCursors({});
  }, [workspaceScope, debouncedQuery, activeTag]);
  const loadFolderMore = useCallback(async (folder: string | null) => {
    const key = folder ?? '__none';
    if (folderLoading) return;
    setFolderLoading(key);
    try {
      const result = await fetchPadPage({
        workspaceId: workspaceScope,
        folder: folder ?? '__none',
        titleQuery: debouncedQuery || null,
        tag: activeTag,
        sort: 'sidebar',
        cursor: folderCursors[key] ?? null,
        limit: 200,
      });
      setFolderExtras(prev => {
        const seen = new Set((prev[key] ?? []).map(tab => tab.id));
        return {
          ...prev,
          [key]: [...(prev[key] ?? []), ...result.items.filter(tab => !seen.has(tab.id))],
        };
      });
      setFolderCursors(prev => ({ ...prev, [key]: result.nextCursor }));
    } catch {
      // Keep what is shown; the button stays for a retry.
    } finally {
      setFolderLoading(null);
    }
  }, [workspaceScope, debouncedQuery, activeTag, folderCursors, folderLoading]);
  const [tagsExpanded, setTagsExpanded] = useState(false);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [languageOpen, setLanguageOpen] = useState(false);
  const toolsMenuRef = useRef<HTMLDivElement>(null);
  useMenuKeyboard(toolsMenuRef, toolsOpen, () => { setToolsOpen(false); setLanguageOpen(false); });
  const currentLanguage = normalizeLang(i18n.language) ?? 'fr';

  // Flashcards due today: server count (fetchStats, the same source as
  // ReviewDashboard) via useDueFlashcards. Was counting the legacy
  // localStorage FSRS map, which the server-side queue no longer writes
  // to — the badge silently disagreed with the review dashboard.
  const dueFlashcards = useDueFlashcards(isAuthenticated);
  const [shareFolder, setShareFolder] = useState<string | null>(null);
  // A folder whose pads all belong to one other user is that user's
  // folder: a folder admin manages it by naming the owner (#63).
  // Mixed/own folders resolve as the signed-in user's own.
  const shareFolderOwnerId = useMemo(() => {
    if (!shareFolder) return undefined;
    const owners = new Set(
      [...tabs, ...(libraryPage.items ?? [])]
        .filter(tab => tab.folder === shareFolder).map(tab => tab.ownerId),
    );
    if (owners.size !== 1) return undefined;
    const [owner] = owners;
    return owner && owner !== currentUserId ? owner : undefined;
  }, [shareFolder, tabs, libraryPage.items, currentUserId]);
  // #346: folder creation menu ("Page de dessin vierge ici" /
  // "Nouveau document ici"), opened by right-click on the folder
  // header or its + button (the touch path on phones).
  const [folderMenu, setFolderMenu] = useState<{ visible: boolean; x: number; y: number; folder: string }>({
    visible: false, x: 0, y: 0, folder: '',
  });
  const folderMenuRef = useRef<HTMLDivElement>(null);
  useMenuKeyboard(folderMenuRef, folderMenu.visible, () => setFolderMenu(prev => ({ ...prev, visible: false })));
  const [contextMenu, setContextMenu] = useState<ContextMenuState>({
    visible: false, x: 0, y: 0, padId: '', padName: '',
  });

  // Multi-selection: Cmd/Ctrl+click toggles, Shift+click range-selects.
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [bulkEditor, setBulkEditor] = useState<'folder' | 'tags' | null>(null);
  const [editorTargetIds, setEditorTargetIds] = useState<string[]>([]);
  const [bulkValue, setBulkValue] = useState('');
  const lastClickedRef = useRef<string | null>(null);
  const closeBulkEditor = () => {
    setBulkEditor(null);
    setEditorTargetIds([]);
    setBulkValue('');
  };
  const clearSelection = useCallback(() => {
    setSelectedIds(new Set());
    closeBulkEditor();
  }, []);

  // Escape clears an active multi-selection.
  useEffect(() => {
    if (selectedIds.size === 0) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') clearSelection(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selectedIds.size, clearSelection]);

  const allTags = useMemo(
    () => summary
      ? summary.tags.map(entry => entry.tag).filter(tag => tag !== 'read-later').sort()
      : Array.from(new Set(tabs.flatMap(t => t.tags || []).filter(tag => tag !== 'read-later'))).sort(),
    [summary, tabs],
  );
  const visibleTags = tagsExpanded ? allTags : allTags.slice(0, 8);
  const tagCounts = useMemo(() => {
    const counts = new Map<string, number>();
    if (summary) {
      for (const entry of summary.tags) {
        if (entry.tag !== 'read-later') counts.set(entry.tag, entry.count);
      }
      return counts;
    }
    for (const tab of tabs) {
      for (const tag of tab.tags || []) {
        if (tag !== 'read-later') counts.set(tag, (counts.get(tag) ?? 0) + 1);
      }
    }
    return counts;
  }, [summary, tabs]);

  const readLaterTabs = useMemo(
    () => overlayKnownTabs(
      readLaterPage.items ?? tabs.filter(t => (t.tags || []).includes('read-later')),
      tabs,
    ),
    [readLaterPage.items, tabs],
  );

  const sortedFiltered = useMemo(() => {
    const extras = Object.values(folderExtras).flat();
    if (libraryPage.items) {
      const seen = new Set(libraryPage.items.map(tab => tab.id));
      const merged = [
        ...libraryPage.items,
        ...extras.filter(tab => !seen.has(tab.id)),
      ];
      // The selected pad is always visible, even when it falls
      // outside the loaded page (deep link, old pad).
      const selected = tabs.find(tab => tab.id === selectedTabId);
      if (selected && !merged.some(tab => tab.id === selected.id)
          && !debouncedQuery && !activeTag) {
        merged.push(selected);
      }
      return overlayKnownTabs(merged, tabs);
    }
    const q = query.toLowerCase().trim();
    return [...tabs]
      .filter(t => {
        const matchQ = !q || textValue(t.title).toLowerCase().includes(q);
        const matchTag = !activeTag || (t.tags || []).includes(activeTag);
        return matchQ && matchTag;
      })
      .sort((a, b) => {
        if (a.isScratch && !b.isScratch) return -1;
        if (!a.isScratch && b.isScratch) return 1;
        return new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime();
      });
  }, [libraryPage.items, folderExtras, tabs, selectedTabId, debouncedQuery, activeTag, query]);

  // ── Folder grouping ──
  const [collapsedFolders, setCollapsedFolders] = useState<Set<string>>(() => {
    try { return new Set(JSON.parse(localStorage.getItem('alcove-collapsed-folders') || '[]')); }
    catch { return new Set(); }
  });
  // Bounded rendering (scale lot 2026-12-19): a folder renders at
  // most SIDEBAR_FOLDER_PAGE rows until explicitly expanded; at
  // 100k pads the unbounded list built 1.4M DOM nodes / 472 MB heap.
  const [folderRowLimits, setFolderRowLimits] = useState<Record<string, number>>({});
  const [rootRowLimit, setRootRowLimit] = useState(200);
  const toggleFolder = useCallback((name: string) => {
    setCollapsedFolders(prev => {
      const n = new Set(prev);
      n.has(name) ? n.delete(name) : n.add(name);
      localStorage.setItem('alcove-collapsed-folders', JSON.stringify([...n]));
      return n;
    });
  }, []);

  const folderNames = useMemo(() => {
    // Legacy folder objects ({id, name, ...}) must never reach the
    // sort: textList extracts names and drops null/number junk.
    const s = new Set<string>(textList(folders));
    if (summary && !debouncedQuery && !activeTag) {
      summary.folders.forEach(entry => { if (entry.folder) s.add(entry.folder); });
    }
    sortedFiltered.forEach(tb => { const f = textValue(tb.folder); if (f) s.add(f); });
    return Array.from(s).sort(compareText);
  }, [sortedFiltered, folders, summary, debouncedQuery, activeTag]);

  const knownFolders = useMemo(
    () => textList([
      ...textList(folders),
      ...(summary ? summary.folders.map(entry => entry.folder) : []),
      ...tabs.map(tb => tb.folder),
    ]).sort(compareText),
    [tabs, folders, summary],
  );
  const folderCounts = useMemo(() => {
    const counts = new Map<string, number>();
    if (summary && !debouncedQuery && !activeTag) {
      for (const entry of summary.folders) {
        counts.set(entry.folder ?? '__none', entry.count);
      }
    }
    return counts;
  }, [summary, debouncedQuery, activeTag]);

  const submitFolder = async () => {
    const name = newFolderName.trim();
    if (!name || !onCreateFolder) return;
    setCreatingFolder(true); setFolderError('');
    try {
      await onCreateFolder(name);
      setNewFolderName(''); setNewFolderOpen(false);
      toast({ message: t('sidebar.folderCreated', { name }), tone: 'success' });
    } catch (e) {
      const message = e instanceof Error ? e.message : t('sidebar.folderCreateError');
      setFolderError(message);
      toast({ message, tone: 'error' });
    } finally { setCreatingFolder(false); }
  };

  // Rename/delete only ever target the signed-in user's own folders:
  // a folder that exists only through someone else's shared pads is
  // theirs, and the server would (rightly) not find it under our name.
  const ownFolders = useMemo(
    () => buildOwnFolders(folders, tabs, libraryPage.items, currentUserId),
    [folders, tabs, libraryPage.items, currentUserId],
  );

  const submitRenameFolder = async (folder: string) => {
    const name = renameFolderValue.trim();
    if (!name || !onRenameFolder || folderBusy) return;
    if (name === folder) { setRenamingFolder(null); return; }
    setFolderBusy(folder);
    try {
      await onRenameFolder(folder, name);
      setRenamingFolder(null);
      toast({ message: t('sidebar.folderRenamed', { name }), tone: 'success' });
    } catch (e) {
      const message = e instanceof Error ? e.message : t('sidebar.folderRenameError');
      toast({ message, tone: 'error' });
    } finally { setFolderBusy(null); }
  };

  // Deleting a folder never deletes pads: the server moves them to the
  // root and revokes the folder's own sharing. The confirmation says
  // exactly that; the success toast reports the server's real count
  // (the sidebar only sees open pads, so a pre-count could lie).
  const deleteFolderAction = async (folder: string) => {
    if (!onDeleteFolder || folderBusy) return;
    const confirmed = await confirm({
      title: t('sidebar.folderDeleteConfirmTitle', { folder }),
      message: t('sidebar.folderDeleteConfirmMessage'),
      confirmLabel: t('sidebar.deleteFolder'),
      danger: true,
    });
    if (!confirmed) return;
    setFolderBusy(folder);
    try {
      const result = await onDeleteFolder(folder);
      toast({
        message: t('sidebar.folderDeleted', {
          name: folder, count: result?.pads_moved_to_root ?? 0,
        }),
        tone: 'success',
      });
    } catch (e) {
      const message = e instanceof Error ? e.message : t('sidebar.folderDeleteError');
      toast({ message, tone: 'error' });
    } finally { setFolderBusy(null); }
  };

  // Flat render sequence: folder groups (alphabetical) then ungrouped pads.
  // Each pad row carries its index into the *visible* pad sequence so Shift-
  // range selection keeps working across the grouped layout.
  type Row =
    | { kind: 'header'; folder: string; count: number }
    | { kind: 'pad'; tab: Tab; flatIndex: number }
    | { kind: 'more'; folder: string | null; remaining: number };
  const rows = useMemo(() => {
    // Single-pass grouping: filtering the whole list once per
    // folder is O(folders x pads) -- 20M comparisons at 100k pads
    // in 200 folders, on every keystroke of the sidebar filter.
    const byFolder = new Map<string, Tab[]>();
    const root: Tab[] = [];
    for (const tab of sortedFiltered) {
      const f = textValue(tab.folder);
      if (f) {
        const list = byFolder.get(f);
        if (list) list.push(tab); else byFolder.set(f, [tab]);
      } else {
        root.push(tab);
      }
    }
    const r: Row[] = [];
    let flat = 0;
    // Global row budget: 200 folders x 200 rows is still 40k DOM
    // rows. Past the budget, folders render header + expand only.
    let rowBudget = 1500 + Object.values(folderRowLimits)
      .reduce((sum, v) => sum + Math.max(0, v - 200), 0)
      + Math.max(0, rootRowLimit - 200);
    for (const f of folderNames) {
      const inFolder = byFolder.get(f) ?? [];
      const total = folderCounts.get(f) ?? inFolder.length;
      r.push({ kind: 'header', folder: f, count: total });
      if (!collapsedFolders.has(f)) {
        const limit = Math.min(folderRowLimits[f] ?? 200, Math.max(rowBudget, 0));
        const shown = inFolder.slice(0, limit);
        rowBudget -= shown.length;
        for (const tab of shown) {
          r.push({ kind: 'pad', tab, flatIndex: flat++ });
        }
        if (total > shown.length) {
          r.push({ kind: 'more', folder: f, remaining: total - shown.length });
        }
      }
    }
    const rootShown = root.slice(0, Math.min(rootRowLimit, Math.max(rowBudget, 0)));
    for (const tab of rootShown) {
      r.push({ kind: 'pad', tab, flatIndex: flat++ });
    }
    const rootTotal = folderCounts.get('__none') ?? root.length;
    if (rootTotal > rootShown.length) {
      r.push({ kind: 'more', folder: null, remaining: rootTotal - rootShown.length });
    }
    return r;
  }, [folderNames, sortedFiltered, collapsedFolders, folderRowLimits, rootRowLimit, selectedTabId, folderCounts]);

  const flatVisibleIds = useMemo(
    () => rows.flatMap(row => (row.kind === 'pad' ? [row.tab.id] : [])),
    [rows],
  );

  const openBulkEditor = (kind: 'folder' | 'tags') => {
    setBulkValue('');
    setBulkEditor(kind);
    setEditorTargetIds([...selectedIds]);
  };

  const openFolderEditor = (padIds: string[]) => {
    setBulkValue('');
    setBulkEditor('folder');
    setEditorTargetIds(padIds);
  };

  const submitBulkAction = (event: React.FormEvent) => {
    event.preventDefault();
    const value = bulkValue.trim();
    if (!value) return;
    if (bulkEditor === 'folder' && onUpdateFolder) {
      editorTargetIds.forEach(padId => onUpdateFolder({ padId, folder: value }));
    } else if (bulkEditor === 'tags' && onUpdateTags) {
      const newTags = value.split(',').map(tag => tag.trim()).filter(Boolean);
      if (newTags.length === 0) return;
      sortedFiltered.filter(tab => editorTargetIds.includes(tab.id)).forEach(tab => {
        const tags = Array.from(new Set([...(tab.tags || []), ...newTags]));
        onUpdateTags({ padId: tab.id, tags });
      });
    } else {
      return;
    }
    clearSelection();
  };

  const removeEditorTargetsFromFolders = () => {
    if (!onUpdateFolder) return;
    editorTargetIds.forEach(padId => onUpdateFolder({ padId, folder: null }));
    clearSelection();
  };

  // Click on a pad row: plain = open, Cmd/Ctrl = toggle, Shift = range-select.
  const handleItemClick = (e: React.MouseEvent | React.KeyboardEvent, tab: Tab, index: number) => {
    if (e.metaKey || e.ctrlKey) {
      e.preventDefault();
      setSelectedIds(prev => {
        const n = new Set(prev);
        n.has(tab.id) ? n.delete(tab.id) : n.add(tab.id);
        return n;
      });
      lastClickedRef.current = tab.id;
      return;
    }
    if (e.shiftKey && lastClickedRef.current) {
      e.preventDefault();
      const ids = flatVisibleIds;
      const a = ids.indexOf(lastClickedRef.current);
      const b = index;
      if (a !== -1) {
        const [lo, hi] = a < b ? [a, b] : [b, a];
        setSelectedIds(prev => {
          const n = new Set(prev);
          for (let i = lo; i <= hi; i++) { const id = ids[i]; if (id) n.add(id); }
          return n;
        });
      }
      return;
    }
    clearSelection();
    lastClickedRef.current = tab.id;
    onSelectPad(tab.id, tab);
  };

  const bulkDelete = () => setBulkDeleteOpen(true);
  // Honest bulk delete: wait for every deletion, then announce what
  // actually happened. Pads that failed stay visible and selected so
  // the user can retry; nothing claims success before the server does.
  const confirmBulkDelete = async () => {
    if (bulkDeleting) return;
    const ids = [...selectedIds];
    setBulkDeleteOpen(false);
    if (!onDeleteBulk) {
      ids.forEach(id => onDelete(id));
      clearSelection();
      return;
    }
    setBulkDeleting(true);
    try {
      const { deletedIds, failures } = await onDeleteBulk(ids);
      if (failures.length === 0) {
        clearSelection();
        toast({ message: t('sidebar.bulkDeleted', { count: deletedIds.length }), tone: 'success' });
      } else {
        setSelectedIds(new Set(failures.map(f => f.padId)));
        const reason = failures[0]?.reason ?? '';
        toast({
          message: deletedIds.length > 0
            ? t('sidebar.bulkDeletePartial', { deleted: deletedIds.length, failed: failures.length, reason })
            : t('sidebar.bulkDeleteFailed', { count: failures.length, reason }),
          tone: 'error',
        });
      }
    } finally {
      setBulkDeleting(false);
    }
  };

  // #346 workspace rule, explicit, never silent magic:
  // - a workspace filter is active: the folder on screen is that
  //   space's folder, the new pad is born in that space;
  // - "Tous": the folder's known own pads give its home -- exactly
  //   one distinct workspace means create there, several means we
  //   refuse and say to pick a workspace first (a folder name can
  //   exist in several spaces), none known (empty folder) falls
  //   back to the same active/default workspace as root creation.
  const resolveFolderWorkspace = useCallback((folder: string): { ok: true; workspaceId?: string } | { ok: false } => {
    if (workspaceScope) return { ok: true, workspaceId: workspaceScope };
    const known = [
      ...tabs,
      ...(libraryPage.items ?? []),
      ...Object.values(folderExtras).flat(),
    ].filter(tab => tab.folder === folder
      && (!currentUserId || tab.ownerId === currentUserId)
      && tab.workspaceId);
    const homes = new Set(known.map(tab => tab.workspaceId));
    if (homes.size > 1) return { ok: false };
    const [home] = [...homes];
    return home ? { ok: true, workspaceId: home } : { ok: true };
  }, [workspaceScope, tabs, libraryPage.items, folderExtras, currentUserId]);

  const createInFolder = useCallback((kind: 'canvas' | 'document', folder: string, workspaceId?: string) => {
    const create = kind === 'canvas' ? onNewCanvasInFolder : onNewDocumentInFolder;
    if (!create) return;
    // Filed at birth, so it is visible in the folder at once:
    // unfold the folder rather than hiding the new pad inside it.
    setCollapsedFolders(prev => {
      if (!prev.has(folder)) return prev;
      const next = new Set(prev);
      next.delete(folder);
      try { localStorage.setItem('alcove-collapsed-folders', JSON.stringify([...next])); } catch { /* private mode */ }
      return next;
    });
    recordCreation('sidebar', kind === 'canvas' ? 'drawing' : 'document');
    void create(folder, workspaceId);
  }, [onNewCanvasInFolder, onNewDocumentInFolder]);

  const createHere = useCallback((kind: 'canvas' | 'document', folder: string) => {
    const resolved = resolveFolderWorkspace(folder);
    if (!resolved.ok) {
      toast({ message: t('sidebar.folderMultiWorkspace', { folder }), tone: 'error' });
      return;
    }
    createInFolder(kind, folder, resolved.workspaceId);
  }, [resolveFolderWorkspace, createInFolder, toast, t]);

  const openFolderMenu = (e: React.MouseEvent, folder: string) => {
    e.preventDefault();
    e.stopPropagation();
    setFolderMenu({ visible: true, x: e.clientX, y: e.clientY, folder });
  };

  const openFolderMenuFromBtn = (e: React.MouseEvent, folder: string) => {
    e.preventDefault();
    e.stopPropagation();
    const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
    setFolderMenu({ visible: true, x: rect.right - 220, y: rect.bottom + 4, folder });
  };

  const openContextMenu = (e: React.MouseEvent, tab: Tab) => {
    e.preventDefault();
    e.stopPropagation();
    setContextMenu({ visible: true, x: e.clientX, y: e.clientY, padId: tab.id, padName: tab.title });
  };

  const openContextMenuFromBtn = (e: React.MouseEvent, tab: Tab) => {
    e.preventDefault();
    e.stopPropagation();
    const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
    setContextMenu({ visible: true, x: rect.right + 4, y: rect.top, padId: tab.id, padName: tab.title });
  };

  // Keyboard access to a pad row: Enter/Space opens it (Ctrl/Shift keep their
  // multi-select meaning), the Menu key or Shift+F10 opens its actions menu.
  // Arrow keys walk the file list (folder headers included), Home/End
  // jump to the ends: the items were Tab stops with Enter/Space and
  // Shift+F10 only, so reaching the 30th pad meant 30 Tabs (issue
  // #33 audit 2026-12-21). Focus only, never selection: Enter opens.
  const focusListRow = (current: HTMLElement, key: string) => {
    const list = current.closest('.pad-sidebar__list');
    if (!list) return false;
    const rows = Array.from(
      list.querySelectorAll<HTMLElement>('.pad-sidebar__folder-toggle, .pad-sidebar__item'),
    );
    const at = rows.indexOf(current);
    if (at === -1 || rows.length === 0) return false;
    const next =
      key === 'Home' ? 0
      : key === 'End' ? rows.length - 1
      : key === 'ArrowDown' ? Math.min(at + 1, rows.length - 1)
      : Math.max(at - 1, 0);
    rows[next]?.focus();
    return true;
  };
  const handleListKeyDown = (e: React.KeyboardEvent<HTMLElement>) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'Home' && e.key !== 'End') return;
    if (focusListRow(e.currentTarget, e.key)) e.preventDefault();
  };

  const handleItemKeyDown = (e: React.KeyboardEvent<HTMLElement>, tab: Tab, index: number) => {
    if (e.target !== e.currentTarget) return;
    if (e.key === 'Enter' || e.key === ' ') {
      handleItemClick(e, tab, index);
      e.preventDefault();
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Home' || e.key === 'End') {
      handleListKeyDown(e);
    } else if (e.key === 'ContextMenu' || (e.key === 'F10' && e.shiftKey)) {
      e.preventDefault();
      const rect = e.currentTarget.getBoundingClientRect();
      setContextMenu({ visible: true, x: rect.left + 24, y: rect.bottom, padId: tab.id, padName: tab.title });
    }
  };

  const closeContextMenu = () => setContextMenu(prev => ({ ...prev, visible: false }));
  const ctxTab = sortedFiltered.find(t => t.id === contextMenu.padId) ?? tabs.find(t => t.id === contextMenu.padId);

  const destinations: { id: Exclude<NavDestination, null>; label: string; icon: React.ReactNode; onClick: () => void; badge?: number }[] = nav ? [
    { id: 'home', label: t('nav.home'), icon: <Home size={19} />, onClick: nav.onHome },
    { id: 'search', label: t('nav.search'), icon: <Search size={19} />, onClick: nav.onSearch },
    { id: 'chat', label: t('nav.assistant'), icon: <MessageCircle size={19} />, onClick: nav.onChat },
    { id: 'graph', label: t('nav.graph'), icon: <Network size={19} />, onClick: nav.onGraph },
    { id: 'review', label: t('nav.review'), icon: <GraduationCap size={19} />, onClick: nav.onReview, badge: dueFlashcards },
    { id: 'favorites', label: t('nav.favorites'), icon: <Bookmark size={19} />, onClick: nav.onFavorites },
    ...(nav.onTrash ? [{ id: 'trash' as const, label: t('sidebar.trash'), icon: <Trash2 size={19} />, onClick: nav.onTrash }] : []),
  ] : [];

  if (collapsed) {
    // Desktop keeps the icon rail; phones swap it for the thumb-first
    // bottom bar (CSS hides one or the other at 768px, issue #117). The
    // expanded state is the file drawer on both.
    return (
      <>
      <nav className="pad-sidebar pad-sidebar--collapsed" aria-label={t('nav.main')}>
        <div className="pad-sidebar__brand" title="Alcove"><AlcoveArch size={24} /></div>
        {isAuthenticated && <WorkspaceSwitcher collapsed />}
        {nav && (
          <button className="pad-sidebar__add" onClick={() => { beginCreationFlow('add-modal'); nav.onAdd(); }} title={t('nav.add')} aria-label={t('nav.add')} data-focus-return="add"><Plus size={21} /></button>
        )}
        {isAuthenticated && (
          <IconButton label={t('create.blankDrawing')} className="pad-sidebar__nav-icon pad-sidebar__drawing" onClick={() => { recordCreation('sidebar', 'drawing'); void onNewCanvas(); }} disabled={isCreatingPad}>
            <PenLine size={19} /><span className="pad-sidebar__nav-tip">{t('create.blankDrawing')}</span>
          </IconButton>
        )}
        <div className="pad-sidebar__nav-icons">
          {destinations.map(d => (
            <IconButton key={d.id} label={d.badge ? t('nav.withBadge', { label: d.label, count: d.badge }) : d.label} className={`pad-sidebar__nav-icon${nav?.active === d.id ? ' pad-sidebar__nav-icon--active' : ''}`} onClick={d.onClick} aria-current={nav?.active === d.id ? 'page' : undefined} data-focus-return={d.id === 'home' ? 'home' : undefined}>
              {d.icon}
              {d.badge ? <span className="pad-sidebar__nav-badge">{d.badge > 99 ? '99+' : d.badge}</span> : null}
              <span className="pad-sidebar__nav-tip">{d.label}</span>
            </IconButton>
          ))}
        </div>
        {isAuthenticated && <NotificationCenter variant="rail" onOpenPad={onSelectPad} />}
        <div className="pad-sidebar__spacer" />
        {nav?.onAccount && (
          <IconButton label={t('mainMenu.account')} className="pad-sidebar__nav-icon" onClick={nav.onAccount}>
            <User size={19} /><span className="pad-sidebar__nav-tip">{t('mainMenu.account')}</span>
          </IconButton>
        )}
        {nav?.onSettings && (
          <IconButton label={t('mainMenu.settings')} className="pad-sidebar__nav-icon" onClick={nav.onSettings}>
            <Settings size={19} /><span className="pad-sidebar__nav-tip">{t('mainMenu.settings')}</span>
          </IconButton>
        )}
        {nav && (
          <IconButton label={t('nav.appearance')} className="pad-sidebar__nav-icon" onClick={nav.onTheme}>
            <Palette size={19} /><span className="pad-sidebar__nav-tip">{t('nav.appearance')}</span>
          </IconButton>
        )}
        <IconButton label={t('sidebar.toggleOpen')} className="pad-sidebar__nav-icon" onClick={onToggleCollapse}>
          <ChevronRight size={16} /><span className="pad-sidebar__nav-tip">{t('sidebar.files')}</span>
        </IconButton>
      </nav>
      {nav && (
        <MobileBottomNav
          active={nav.active}
          reviewBadge={dueFlashcards}
          onHome={nav.onHome}
          onSearch={nav.onSearch}
          onAdd={nav.onAdd}
          onDraw={() => { void onNewCanvas(); }}
          drawDisabled={isCreatingPad || !isAuthenticated}
          onReview={nav.onReview}
          onFiles={onToggleCollapse}
        />
      )}
      </>
    );
  }

  return (
    <>
    {/* Phone drawer scrim (issue #117): tap outside to close. Hidden on
        desktop, where the expanded sidebar is a permanent column. */}
    <div className="pad-sidebar-backdrop" onClick={onToggleCollapse} aria-hidden="true" />
    <aside className="pad-sidebar" aria-label={t('sidebar.files')}>
      {/* Header : brand + add + collapse, then the global destinations.
          One navigation column only (issue #23). */}
      <div className="pad-sidebar__header">
        <span className="pad-sidebar__brand pad-sidebar__brand--sm" title="Alcove"><AlcoveArch size={20} /></span>
        <span className="pad-sidebar__wordmark">Alcove</span>
        {isAuthenticated && <NotificationCenter onOpenPad={onSelectPad} />}
        {nav && (
          <button className="pad-sidebar__add pad-sidebar__add--sm" onClick={() => { beginCreationFlow('add-modal'); nav.onAdd(); }} title={t('nav.add')} aria-label={t('nav.add')} data-focus-return="add"><Plus size={17} /></button>
        )}
        <IconButton size="sm" label={t('sidebar.toggleClose')}
          onClick={onToggleCollapse}
        >
          <ChevronLeft size={15} />
        </IconButton>
      </div>

      {isAuthenticated && <WorkspaceSwitcher />}

      {nav && (
        <nav className="pad-sidebar__nav" aria-label={t('nav.main')}>
          {destinations.map(d => (
            <button key={d.id} className={`pad-sidebar__nav-item${nav.active === d.id ? ' pad-sidebar__nav-item--active' : ''}`} onClick={d.onClick} title={d.label} aria-current={nav.active === d.id ? 'page' : undefined} data-focus-return={d.id === 'home' ? 'home' : undefined}>
              <span className="pad-sidebar__nav-item-icon">{d.icon}</span>
              <span className="pad-sidebar__nav-item-label">{d.label}</span>
              {d.badge ? <Badge tone="accent">{d.badge > 99 ? '99+' : d.badge}</Badge> : null}
            </button>
          ))}
        </nav>
      )}

      {/* Search */}
      <div className="pad-sidebar__search-row">
        <Input
          className="pad-sidebar__search"
          type="text"
          aria-label={t('sidebar.filter')}
          placeholder={t('sidebar.filter')}
          value={query}
          onChange={e => setQuery(e.target.value)}
          spellCheck={false}
        />
      </div>

      {/* File list */}
      <div className="pad-sidebar__section pad-sidebar__section--fill">
        <div className="pad-sidebar__section-header">
          <h2 className="pad-sidebar__section-label">{t('sidebar.files').toUpperCase()}</h2>
          {isAuthenticated && (
            <div className="pad-sidebar__section-actions">
              {onCreateFolder && <IconButton size="sm" label={t('sidebar.newFolder')} onClick={() => setNewFolderOpen(v => !v)}><FolderPlus size={14} /></IconButton>}
              <IconButton size="sm" label={t('sidebar.newNote')}
                onClick={() => { beginCreationFlow('template-dialog'); void onNewNote(); }}
                disabled={isCreatingPad}
              >
                <FilePlus size={14} />
              </IconButton>
              {/* Labelled, not icon-only: from an open document this is
                  the drawing entry point, and the 5-second test (#344)
                  showed a bare 14px pencil at 62% opacity is not
                  identifiable next to the new-note icon. */}
              <button type="button" className="pad-sidebar__drawing-btn"
                aria-label={t('sidebar.newCanvas')} title={t('sidebar.newCanvas')}
                onClick={() => { recordCreation('sidebar', 'drawing'); void onNewCanvas(); }}
                disabled={isCreatingPad}
              >
                <PenLine size={14} /> {t('nav.drawShort')}
              </button>
            </div>
          )}
        </div>

        {newFolderOpen && (
          <div className="pad-sidebar__new-folder" role="group" aria-label={t('sidebar.createFolder')}>
            <Folder size={13} />
            <Input autoFocus value={newFolderName} onChange={e => setNewFolderName(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') submitFolder(); if (e.key === 'Escape') setNewFolderOpen(false); }} placeholder={t('sidebar.folderName')} aria-label={t('sidebar.folderName')} maxLength={80} />
            <IconButton size="sm" label={t('sidebar.createFolderAction')} onClick={submitFolder} disabled={!newFolderName.trim() || creatingFolder}><Check size={14} /></IconButton>
            <IconButton size="sm" label={t('sidebar.cancelFolderCreation')} onClick={() => setNewFolderOpen(false)}><X size={14} /></IconButton>
            {folderError && <span role="alert">{folderError}</span>}
          </div>
        )}

        {/* Bulk-action bar — shown while a multi-selection is active */}
        {selectedIds.size > 0 && (
          <div className="pad-sidebar__bulk-bar">
            <span className="pad-sidebar__bulk-count">{t('sidebar.bulkSelected', { count: selectedIds.size })}</span>
            {onUpdateFolder && (
              <IconButton size="sm" label={t('sidebar.bulkFolder')} onClick={() => openBulkEditor('folder')} aria-expanded={bulkEditor === 'folder'}>
                <FolderInput size={13} />
              </IconButton>
            )}
            {onUpdateTags && (
              <IconButton size="sm" label={t('sidebar.bulkTag')} onClick={() => openBulkEditor('tags')} aria-expanded={bulkEditor === 'tags'}>
                <Hash size={13} />
              </IconButton>
            )}
            <IconButton size="sm" label={t('sidebar.bulkDelete')} className="pad-sidebar__bulk-btn--danger" onClick={bulkDelete} disabled={bulkDeleting} aria-busy={bulkDeleting}>
              <Trash2 size={13} />
            </IconButton>
            <IconButton size="sm" label={t('sidebar.bulkClear')} onClick={clearSelection}>
              <X size={13} />
            </IconButton>
          </div>
        )}

        {bulkEditor && editorTargetIds.length > 0 && (
          <form className="pad-sidebar__bulk-editor" onSubmit={submitBulkAction} role="group" aria-label={t(bulkEditor === 'folder' ? 'sidebar.bulkFolder' : 'sidebar.bulkTag')}>
            <label className="pad-sidebar__bulk-label" htmlFor="pad-sidebar-bulk-value">
              {t(bulkEditor === 'folder' ? 'sidebar.folderDestination' : 'sidebar.bulkTagPrompt')}
            </label>
            <Input
              id="pad-sidebar-bulk-value"
              autoFocus
              value={bulkValue}
              onChange={event => setBulkValue(event.target.value)}
              onKeyDown={event => { if (event.key === 'Escape') closeBulkEditor(); }}
              list={bulkEditor === 'folder' ? 'pad-sidebar-folder-suggestions' : undefined}
              placeholder={bulkEditor === 'folder' ? t('sidebar.folderExisting') : t('sidebar.bulkTagPrompt')}
              aria-label={t(bulkEditor === 'folder' ? 'sidebar.folderDestination' : 'sidebar.bulkTagPrompt')}
            />
            {bulkEditor === 'folder' && knownFolders.length > 0 && (
              <datalist id="pad-sidebar-folder-suggestions">
                {knownFolders.map(folder => <option key={folder} value={folder} />)}
              </datalist>
            )}
            <Button type="submit" size="sm" disabled={!bulkValue.trim()}>{t('sidebar.bulkApply')}</Button>
            {bulkEditor === 'folder' && <Button type="button" variant="ghost" size="sm" onClick={removeEditorTargetsFromFolders}>{t('sidebar.folderRemove')}</Button>}
            <Button type="button" variant="ghost" size="sm" onClick={closeBulkEditor}>{t('sidebar.bulkCancel')}</Button>
          </form>
        )}

        <div className="pad-sidebar__list">
          {sortedFiltered.length === 0 && (
            workspaceFiltered && !query && (summary?.total ?? tabs.length) === 0 ? (
              <EmptyState
                icon={<FileText size={20} />}
                title={t('workspaces.emptyTitle')}
                description={t('workspaces.emptyDescription')}
                action={onShowAllWorkspaces ? <Button variant="ghost" size="sm" onClick={onShowAllWorkspaces}>{t('workspaces.showAll')}</Button> : undefined}
              />
            ) : (
              <EmptyState
                icon={<FileText size={20} />}
                title={t('sidebar.noFiles')}
                action={query ? <Button variant="ghost" size="sm" onClick={() => setQuery('')}>{t('sidebar.clearFilter')}</Button> : undefined}
              />
            )
          )}
          {rows.map(row => {
            if (row.kind === 'header') {
              const isCollapsed = collapsedFolders.has(row.folder);
              if (renamingFolder === row.folder) {
                return (
                  <div key={`folder-${row.folder}`} className="pad-sidebar__new-folder" role="group" aria-label={t('sidebar.renameFolder', { folder: row.folder })}>
                    <Folder size={13} />
                    <Input autoFocus value={renameFolderValue} onChange={e => setRenameFolderValue(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') void submitRenameFolder(row.folder); if (e.key === 'Escape') setRenamingFolder(null); }} aria-label={t('sidebar.folderName')} maxLength={80} />
                    <IconButton size="sm" label={t('common.rename')} onClick={() => void submitRenameFolder(row.folder)} disabled={!renameFolderValue.trim() || folderBusy === row.folder}><Check size={14} /></IconButton>
                    <IconButton size="sm" label={t('common.cancel')} onClick={() => setRenamingFolder(null)}><X size={14} /></IconButton>
                  </div>
                );
              }
              const isOwnFolder = ownFolders.has(row.folder);
              const canCreateHere = isAuthenticated && isOwnFolder
                && Boolean(onNewCanvasInFolder && onNewDocumentInFolder);
              return (
                <div
                  key={`folder-${row.folder}`}
                  className="pad-sidebar__folder-header"
                  {...(canCreateHere ? { onContextMenu: (e: React.MouseEvent) => openFolderMenu(e, row.folder) } : {})}
                >
                  <button
                    className="pad-sidebar__folder-toggle"
                    onClick={() => toggleFolder(row.folder)}
                    onKeyDown={handleListKeyDown}
                    title={row.folder}
                    aria-expanded={!isCollapsed}
                  >
                    {isCollapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
                    <Folder size={12} className="pad-sidebar__folder-icon" />
                    <span className="pad-sidebar__folder-name">{row.folder}</span>
                    <Badge>{row.count}</Badge>
                  </button>
                  {canCreateHere && (
                    <IconButton
                      size="sm"
                      label={t('sidebar.createInFolder', { folder: row.folder })}
                      onClick={e => openFolderMenuFromBtn(e, row.folder)}
                      disabled={isCreatingPad}
                      aria-haspopup="menu"
                      aria-expanded={folderMenu.visible && folderMenu.folder === row.folder}
                    >
                      <Plus size={12} />
                    </IconButton>
                  )}
                  {/* Phone: the label shows next to the icon (CSS) so
                      folder sharing is discoverable; desktop keeps the
                      icon-only button. Same visibility as before. */}
                  <IconButton
                    size="sm"
                    className="pad-sidebar__folder-share"
                    label={t('sidebar.shareFolder', { folder: row.folder })}
                    onClick={() => setShareFolder(row.folder)}
                  >
                    <Share2 size={12} aria-hidden="true" />
                    <span className="pad-sidebar__folder-share-label" aria-hidden="true">{t('workspaces.settings.shareShort')}</span>
                  </IconButton>
                  {onFolderConcepts && isOwnFolder && (
                    <IconButton
                      size="sm"
                      label={t('sidebar.folderConcepts', { folder: row.folder })}
                      onClick={() => onFolderConcepts(row.folder)}
                    >
                      <Sparkles size={12} />
                    </IconButton>
                  )}
                  {onRenameFolder && isOwnFolder && (
                    <IconButton
                      size="sm"
                      label={t('sidebar.renameFolder', { folder: row.folder })}
                      onClick={() => { setRenameFolderValue(row.folder); setRenamingFolder(row.folder); }}
                      disabled={folderBusy === row.folder}
                    >
                      <Pencil size={12} />
                    </IconButton>
                  )}
                  {onDeleteFolder && isOwnFolder && (
                    <IconButton
                      size="sm"
                      label={t('sidebar.deleteFolderNamed', { folder: row.folder })}
                      onClick={() => void deleteFolderAction(row.folder)}
                      disabled={folderBusy === row.folder}
                    >
                      <Trash2 size={12} />
                    </IconButton>
                  )}
                </div>
              );
            }
            if (row.kind === 'more') {
              return (
                <button
                  key={`more-${row.folder ?? 'root'}`}
                  type="button"
                  className="pad-sidebar__item pad-sidebar__item--more"
                  onKeyDown={handleListKeyDown}
                  onClick={() => {
                    if (row.folder) {
                      setFolderRowLimits(prev => ({
                        ...prev,
                        [row.folder as string]: (prev[row.folder as string] ?? 200) + 500,
                      }));
                    } else {
                      setRootRowLimit(v => v + 500);
                    }
                    void loadFolderMore(row.folder);
                  }}
                >
                  <span className="pad-sidebar__item-title">
                    {t('dashboard.showMore', { count: row.remaining })}
                  </span>
                </button>
              );
            }
            const { tab, flatIndex } = row;
            return (
              <div
                key={tab.id}
                className={[
                  'pad-sidebar__item',
                  tab.folder ? 'pad-sidebar__item--in-folder' : '',
                  selectedTabId === tab.id ? 'pad-sidebar__item--active' : '',
                  selectedIds.has(tab.id) ? 'pad-sidebar__item--multiselected' : '',
                  tab.isScratch ? 'pad-sidebar__item--scratch' : '',
                ].filter(Boolean).join(' ')}
                role="button"
                tabIndex={0}
                aria-label={tab.title}
                aria-current={selectedTabId === tab.id ? 'true' : undefined}
                onPointerEnter={() => prefetchPadEditor(tab.padType)}
                onFocus={() => prefetchPadEditor(tab.padType)}
                onClick={e => handleItemClick(e, tab, flatIndex)}
                onKeyDown={e => handleItemKeyDown(e, tab, flatIndex)}
                onContextMenu={e => openContextMenu(e, tab)}
                title={tab.title}
              >
                <span className="pad-sidebar__item-icon">
                  <PadIcon tab={tab} />
                </span>
                <span className="pad-sidebar__item-title">{tab.title}</span>
                {(tab.tags?.length ?? 0) > 0 && (
                  <span
                    className="pad-sidebar__item-dot"
                    title={(tab.tags || []).map(t => '#' + t).join(' ')}
                  />
                )}
                <button
                  className="pad-sidebar__item-more"
                  onClick={e => openContextMenuFromBtn(e, tab)}
                  title={t('sidebar.options')}
                  tabIndex={-1}
                >
                  <MoreHorizontal size={12} />
                </button>
              </div>
            );
          })}
          {folderPage?.foldersCursor && (
            <div>
              {folderPage.foldersFailed && <span role="alert">{t('dashboard.moreFailed')}</span>}
              <button type="button" disabled={folderPage.foldersLoading} onClick={folderPage.loadMoreFolders}>
                {folderPage.foldersLoading ? t('editor.loading') :
                  t('dashboard.showMore', { count: folderPage.foldersTotal - folders.length })}
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Reading list */}
      {readLaterTabs.length > 0 && (
        <div className="pad-sidebar__section">
          <div className="pad-sidebar__section-header">
            <Bookmark size={10} className="pad-sidebar__section-icon" />
            <span className="pad-sidebar__section-label">{t('sidebar.reading').toUpperCase()}</span>
          </div>
          <div className="pad-sidebar__list pad-sidebar__list--compact">
            {readLaterTabs.slice(0, 50).map(tab => (
              <div
                key={tab.id}
                className={`pad-sidebar__item${selectedTabId === tab.id ? ' pad-sidebar__item--active' : ''}`}
                onClick={() => onSelectPad(tab.id, tab)}
                {...pressable(() => onSelectPad(tab.id, tab))}
                aria-label={tab.title}
                aria-current={selectedTabId === tab.id ? 'true' : undefined}
                onContextMenu={e => openContextMenu(e, tab)}
                title={tab.title}
              >
                <span className="pad-sidebar__item-icon"><PadIcon tab={tab} /></span>
                <span className="pad-sidebar__item-title">{tab.title}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Tags */}
      {allTags.length > 0 && (
        <div className="pad-sidebar__section">
          <div className="pad-sidebar__section-header">
            <Hash size={10} className="pad-sidebar__section-icon" />
            <span className="pad-sidebar__section-label">{t('sidebar.tags').toUpperCase()}</span>
          </div>
          <div className="pad-sidebar__tags">
            {visibleTags.map(tag => (
              <button
                key={tag}
                className={`pad-sidebar__tag${activeTag === tag ? ' pad-sidebar__tag--active' : ''}`}
                aria-pressed={activeTag === tag}
                onClick={() => setActiveTag(t => t === tag ? null : tag)}
              >
                <span className="pad-sidebar__tag-name">#{tag}</span>
                <span className="pad-sidebar__tag-count">{tagCounts.get(tag) ?? 0}</span>
              </button>
            ))}
            {allTags.length > 8 && (
              <button
                className="pad-sidebar__tag pad-sidebar__tag--more"
                onClick={() => setTagsExpanded(v => !v)}
                aria-expanded={tagsExpanded}
              >
                {tagsExpanded ? '−' : `+${allTags.length - 8}`}
              </button>
            )}
          </div>
        </div>
      )}

      <div className="pad-sidebar__spacer" />

      {toolsOpen && (
        <div ref={toolsMenuRef} className="pad-sidebar__tools" role="menu" aria-label={t('sidebar.tools')}>
          <div className="pad-sidebar__tools-title">{t('sidebar.tools')}</div>
          {nav?.onExportZip && <button role="menuitem" onClick={() => { nav.onExportZip?.(); setToolsOpen(false); }}><Archive size={15} />{t('mainMenu.exportAllZip')}</button>}
          {onTogglePomodoro && <button role="menuitem" onClick={() => { onTogglePomodoro(); setToolsOpen(false); }}><Timer size={15} />{t('sidebar.pomodoro')}</button>}
          {onAddFromLink && <button role="menuitem" onClick={() => { onAddFromLink(); setToolsOpen(false); }}><Link2 size={15} />{t('sidebar.addFromLink')}</button>}
          {onSmartResearch && <button role="menuitem" onClick={() => { onSmartResearch(); setToolsOpen(false); }}><Telescope size={15} />{t('sidebar.smartResearch')}</button>}
          {onImportObsidian && <button role="menuitem" onClick={() => { onImportObsidian(); setToolsOpen(false); }}><Upload size={15} />{t('sidebar.importObsidian')}</button>}
          {onFlashcardStudio && <button role="menuitem" onClick={() => { onFlashcardStudio(); setToolsOpen(false); }}><BookOpen size={15} />{t('sidebar.flashcards')}{dueFlashcards > 0 && <Badge tone="accent">{dueFlashcards}</Badge>}</button>}
          {onReviewDashboard && <button role="menuitem" onClick={() => { onReviewDashboard(); setToolsOpen(false); }}><GraduationCap size={15} />{t('sidebar.review')}</button>}
          {onLibraryHealth && <button role="menuitem" onClick={() => { onLibraryHealth(); setToolsOpen(false); }}><Copy size={15} />{t('sidebar.libraryHealth')}</button>}
          {onTagControl && <button role="menuitem" onClick={() => { onTagControl(); setToolsOpen(false); }}><Hash size={15} />{t('sidebar.tagControl')}</button>}
          {onCaptureInbox && <button role="menuitem" onClick={() => { onCaptureInbox(); setToolsOpen(false); }}><Inbox size={15} />{t('sidebar.captureInbox')}</button>}
          <button
            role="menuitem"
            aria-expanded={languageOpen}
            aria-haspopup="true"
            onClick={() => setLanguageOpen(v => !v)}
          >
            <Globe size={15} />
            <span>{t('settings.language')}</span>
            <span className="pad-sidebar__tools-lang-code">{LANGUAGES[currentLanguage].shortCode}</span>
            <ChevronDown size={14} className={languageOpen ? 'pad-sidebar__tools-chevron--open' : undefined} />
          </button>
          {languageOpen && (
            <div className="pad-sidebar__language-options" role="group" aria-label={t('settings.language')}>
              {(Object.entries(LANGUAGES) as [LangCode, { label: string; shortCode: string }][]).map(([code, { label, shortCode }]) => (
                <button
                  key={code}
                  role="menuitemradio"
                  aria-checked={currentLanguage === code}
                  lang={code}
                  onPointerEnter={() => preloadLanguage(code)}
                  onFocus={() => preloadLanguage(code)}
                  onClick={() => { void setLanguage(code); setLanguageOpen(false); setToolsOpen(false); }}
                >
                  <span className="pad-sidebar__language-check" aria-hidden="true">
                    {currentLanguage === code && <Check size={14} />}
                  </span>
                  <span>{label}</span>
                  <span className="pad-sidebar__tools-lang-code">{shortCode}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Compte / Réglages libellés en bas de colonne : ils ne vivaient que
          dans le menu hamburger du canvas, invisibles partout ailleurs. */}
      {(nav?.onAccount || nav?.onSettings) && (
        <div className="pad-sidebar__account-row">
          {nav.onAccount && (
            <button className="pad-sidebar__nav-item" onClick={nav.onAccount} title={t('mainMenu.account')}>
              <span className="pad-sidebar__nav-item-icon"><User size={17} /></span>
              <span className="pad-sidebar__nav-item-label">{t('mainMenu.account')}</span>
            </button>
          )}
          {nav.onSettings && (
            <button className="pad-sidebar__nav-item" onClick={nav.onSettings} title={t('mainMenu.settings')}>
              <span className="pad-sidebar__nav-item-icon"><Settings size={17} /></span>
              <span className="pad-sidebar__nav-item-label">{t('mainMenu.settings')}</span>
            </button>
          )}
        </div>
      )}

      {/* Outils contextuels à l'éditeur. Les destinations globales vivent
          en haut de cette même colonne, stables quelle que soit la vue. */}
      <div className="pad-sidebar__bottom">
        {onToggleSplit && (
          <IconButton size="sm" label={t('sidebar.split')} className={splitActive ? 'pad-sidebar__icon-btn--active' : undefined} onClick={onToggleSplit}>
            <Columns2 size={16} />
          </IconButton>
        )}
        {onToggleAI && (
          <IconButton size="sm" label={t('ai.title')} className={aiActive ? 'pad-sidebar__icon-btn--active' : undefined} onClick={onToggleAI}>
            <Bot size={16} />
          </IconButton>
        )}
        {onQuickCapture && (
          <IconButton size="sm" label={t('sidebar.quickCapture')} onClick={onQuickCapture}>
            <Zap size={15} />
          </IconButton>
        )}
        <IconButton size="sm" label={t('sidebar.tools')} className={toolsOpen ? 'pad-sidebar__icon-btn--active' : undefined} onClick={() => { setToolsOpen(v => !v); setLanguageOpen(false); }} aria-expanded={toolsOpen}>
          <MoreHorizontal size={16} />
        </IconButton>
        <span className="pad-sidebar__bottom-spacer" />
        {nav && (
          <IconButton size="sm" label={t('nav.appearance')} onClick={nav.onTheme}>
            <Palette size={15} />
          </IconButton>
        )}
        {onShortcuts && (
          <IconButton size="sm" label={t('sidebar.shortcuts')} onClick={onShortcuts}>
            <Keyboard size={15} />
          </IconButton>
        )}
      </div>

      <Dialog
        open={bulkDeleteOpen}
        onClose={() => setBulkDeleteOpen(false)}
        title={t('sidebar.bulkDelete')}
      >
        <p>{t('sidebar.bulkDeleteConfirm', { count: selectedIds.size })}</p>
        <div className="pad-sidebar__dialog-actions">
          <Button variant="ghost" size="sm" onClick={() => setBulkDeleteOpen(false)}>{t('sidebar.bulkCancel')}</Button>
          <Button variant="danger" size="sm" onClick={confirmBulkDelete}>{t('sidebar.bulkDelete')}</Button>
        </div>
      </Dialog>

      {shareFolder !== null && (
        <ShareDialog
          open
          onClose={() => setShareFolder(null)}
          target={{
            kind: 'folder',
            folder: shareFolder,
            ...(shareFolderOwnerId ? { ownerId: shareFolderOwnerId } : {}),
          }}
        />
      )}

      {/* #346 folder creation menu */}
      {folderMenu.visible && (
        <>
          <div
            className="pad-sidebar__folder-menu-backdrop"
            onClick={() => setFolderMenu(prev => ({ ...prev, visible: false }))}
            aria-hidden="true"
          />
          <div
            ref={folderMenuRef}
            className="pad-sidebar__folder-menu"
            role="menu"
            aria-label={t('sidebar.createInFolder', { folder: folderMenu.folder })}
            style={{
              left: Math.max(8, Math.min(folderMenu.x, window.innerWidth - 228)),
              top: Math.max(8, Math.min(folderMenu.y, window.innerHeight - 120)),
            }}
            onContextMenu={e => e.preventDefault()}
          >
            <button
              type="button"
              role="menuitem"
              disabled={isCreatingPad}
              onClick={() => { const f = folderMenu.folder; setFolderMenu(prev => ({ ...prev, visible: false })); createHere('canvas', f); }}
            >
              <PenLine size={14} />
              <span>{t('sidebar.newDrawingHere')}</span>
            </button>
            <button
              type="button"
              role="menuitem"
              disabled={isCreatingPad}
              onClick={() => { const f = folderMenu.folder; setFolderMenu(prev => ({ ...prev, visible: false })); createHere('document', f); }}
            >
              <FileText size={14} />
              <span>{t('sidebar.newDocumentHere')}</span>
            </button>
          </div>
        </>
      )}

      {/* Context menu */}
      {contextMenu.visible && ctxTab && (
        <TabContextMenu
          bannerEditing={bannerEditing}
          x={contextMenu.x}
          y={contextMenu.y}
          padId={contextMenu.padId}
          padName={contextMenu.padName}
          sharingPolicy={ctxTab.sharingPolicy}
          {...(currentUserId !== undefined ? { currentUserId } : {})}
          tabOwnerId={ctxTab.ownerId}
          {...(ctxTab.theme !== undefined ? { currentTheme: ctxTab.theme } : {})}
          {...(ctxTab.tags !== undefined ? { currentTags: ctxTab.tags } : {})}
          onRename={(padId, newName) => onRename({ padId, newName })}
          onDelete={onDelete}
          {...(onDuplicate ? { onDuplicate } : {})}
          onLeaveSharedPad={onLeaveSharedPad}
          onUpdateSharingPolicy={(padId, policy) => onUpdateSharingPolicy({ padId, policy })}
          onUpdateTheme={padId => {
            // Cycle: follow app theme (undefined) → forced dark → forced light → follow app theme
            const theme: 'light' | 'dark' | null =
              ctxTab.theme === undefined ? 'dark' : ctxTab.theme === 'dark' ? 'light' : null;
            onUpdateTheme({ padId, theme });
          }}
          {...(onUpdateTags ? { onUpdateTags: (padId: string, tags: string[]) => onUpdateTags({ padId, tags }) } : {})}
          {...(onUpdateFolder ? { onMoveToFolder: (padId: string) => openFolderEditor([padId]) } : {})}
          {...(ctxTab.folder !== undefined ? { currentFolder: ctxTab.folder } : {})}
          {...(onUpdateTags ? { onToggleReadLater: (padId: string, tags: string[]) => onUpdateTags({ padId, tags }) } : {})}
          onNewDrawing={() => { recordCreation('sidebar', 'drawing'); void onNewCanvas(); }}
          {...(ctxTab.folder && ctxTab.ownerId === currentUserId && onNewCanvasInFolder && onNewDocumentInFolder
            ? {
                // #346 filed-pad variant: same folder, and the
                // pad's own home workspace -- unambiguous even
                // when the folder name spans several spaces.
                onNewDrawingInFolder: () => createInFolder('canvas', ctxTab.folder as string, ctxTab.workspaceId ?? workspaceScope ?? undefined),
                onNewDocumentInFolder: () => createInFolder('document', ctxTab.folder as string, ctxTab.workspaceId ?? workspaceScope ?? undefined),
              }
            : {})}
          onClose={closeContextMenu}
        />
      )}
    </aside>
    </>
  );
};

export default PadSidebar;
