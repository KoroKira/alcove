import React, { useState, useEffect, useRef, useCallback, Suspense } from "react";
import { importWithRetry, lazyWithRetry } from './lib/lazyWithRetry';
import { FilePlus2, LayoutTemplate, MessageSquare, PenLine, Play } from 'lucide-react';
import type { CanvasTemplate } from './constants/templates';
import type { CloneStarterOptions, StarterTemplate } from './ui/TemplateGallery';
import type { ExcalidrawImperativeAPI } from "@atyrode/excalidraw/types";

// Hooks
import ListenQueueDialog from './ui/ListenQueueDialog';
import { useAuthStatus } from "./hooks/useAuthStatus";
import { usePadTabs } from "./hooks/usePadTabs";
import { useCallbackRefState } from "./hooks/useCallbackRefState";
import { useAppConfig } from "./hooks/useAppConfig";
import { useKeyboardShortcuts } from "./hooks/useKeyboardShortcuts";
import { usePad } from "./hooks/usePadData";
import { useStructuredPadData } from "./hooks/useStructuredPadData";
import { snapshotCanvasPad } from "./lib/thumbnailSnapshot";
import { ensureCanvasCollaborators, canvasPaperColor, resolveCanvasItemColors } from "./lib/canvas";

// Components
import CanvasErrorBoundary from './ui/CanvasErrorBoundary';
import AuthDialog from './ui/AuthDialog';
// Type-only: the canvas subtree (and with it the whole Excalidraw fork)
// is loaded lazily below, see CanvasView.tsx / issue #34.
import type { CanvasViewProps } from './ui/CanvasView';
import RulerPanel from './ui/RulerPanel';
import Dashboard from './ui/Dashboard';
import AlcoveArch from './ui/AlcoveArch';
// Heavy pad editors are lazy-loaded — they pull Monaco / Mermaid / KaTeX /
// frappe-gantt, none of which the default canvas view needs.
const DocumentPad = lazyWithRetry(() => import('./pad/DocumentPad'), 'DocumentPad');
const KanbanPad = lazyWithRetry(() => import('./pad/KanbanPad'), 'KanbanPad');
import type { KanbanData } from './pad/KanbanPad';
const GanttPad = lazyWithRetry(() => import('./pad/GanttPad'), 'GanttPad');
import type { GanttData } from './pad/GanttPad';
const DatabasePad = lazyWithRetry(() => import('./pad/DatabasePad'), 'DatabasePad');
import type { DatabaseData } from './pad/DatabasePad';
import { apiFetch } from './api/client';
import { browserTimeZone } from './lib/timezone';
import { useWorkspaceScope } from './hooks/useWorkspaceScope';
import { setWorkspaceScope } from './lib/workspaceScope';
import type { TextAnchor } from './lib/commentAnchors';
import { isCommentsToggleVisible } from './lib/commentsToggleVisibility';
import { shouldMountOnboarding } from './lib/onboardingGate';
import { abandonCreationFlow, beginCreationFlow, cancelCreationFlow, completeCreationFlow, recordCreation } from './lib/creationFunnel';
import { isCmdNDirectEnabled, runCmdN } from './lib/cmdNDirect';
import { useQueryClient } from '@tanstack/react-query';
import { useNetworkStatus } from './hooks/useNetworkStatus';
import { useDocumentTitle } from './hooks/useDocumentTitle';
import OfflineBanner from './ui/OfflineBanner';
const PresentationMode = lazyWithRetry(() => import('./ui/PresentationMode'), 'PresentationMode');
const PadPresentation = lazyWithRetry(() => import('./ui/PadPresentation'), 'PadPresentation');
const CommandPalette = lazyWithRetry(() => import('./ui/CommandPalette'), 'CommandPalette');
// Account (MCP/webhooks) and Settings (tokens/invitations/restore) used to
// live only in the Excalidraw hamburger menu, so they were unreachable from
// the dashboard, documents and every structured pad. They are global
// overlays now, opened from the sidebar and ⌘K (discoverability fix).
const AccountDialog = lazyWithRetry(() => import('./ui/AccountDialog'), 'AccountDialog');
const SettingsDialog = lazyWithRetry(() => import('./ui/SettingsDialog'), 'SettingsDialog');
const GraphView = lazyWithRetry(() => import('./ui/GraphView'), 'GraphView');
import PadSidebar from './ui/PadSidebar';
import MobilePadTitle from './ui/MobilePadTitle';
import { ConfirmProvider, ToastProvider } from './ui/primitives';
const TrashDialog = lazyWithRetry(() => import('./ui/TrashDialog'), 'TrashDialog');
const PomodoroTimer = lazyWithRetry(() => import('./ui/PomodoroTimer'), 'PomodoroTimer');
const DocumentTemplateDialog = lazyWithRetry(() => import('./ui/DocumentTemplateDialog'), 'DocumentTemplateDialog');
// Lazy — statically imports DocumentPad, so keeping it eager would defeat the split.
const SplitDocPanel = lazyWithRetry(() => import('./ui/SplitDocPanel'), 'SplitDocPanel');
const ChatView = lazyWithRetry(() => import('./ui/ChatView'), 'ChatView');
const AIPanel = lazyWithRetry(() => import('./ui/AIPanel'), 'AIPanel');
const CommentsPanel = lazyWithRetry(() => import('./ui/CommentsPanel'), 'CommentsPanel');
const CitedSummaryPanel = lazyWithRetry(() => import('./ui/CitedSummaryPanel'), 'CitedSummaryPanel');
const FolderCompilePanel = lazyWithRetry(() => import('./ui/FolderCompilePanel'), 'FolderCompilePanel');
const QuickCapture = lazyWithRetry(() => import('./ui/QuickCapture'), 'QuickCapture');
const ObsidianImport = lazyWithRetry(() => import('./ui/ObsidianImport'), 'ObsidianImport');
const RecallImport = lazyWithRetry(() => import('./ui/RecallImport'), 'RecallImport');
const BookmarksImport = lazyWithRetry(() => import('./ui/BookmarksImport'), 'BookmarksImport');
const StructuredImport = lazyWithRetry(() => import('./ui/StructuredImport'), 'StructuredImport');
const BookmarkletDialog = lazyWithRetry(() => import('./ui/BookmarkletDialog'), 'BookmarkletDialog');
const AddFromLink = lazyWithRetry(() => import('./ui/AddFromLink'), 'AddFromLink');
const SmartResearch = lazyWithRetry(() => import('./ui/SmartResearch'), 'SmartResearch');
const FlashcardStudio = lazyWithRetry(() => import('./ui/FlashcardStudio'), 'FlashcardStudio');
const ReviewDashboard = lazyWithRetry(() => import('./ui/ReviewDashboard'), 'ReviewDashboard');
const LibraryHealth = lazyWithRetry(() => import('./ui/LibraryHealth'), 'LibraryHealth');
const TagControl = lazyWithRetry(() => import('./ui/TagControl'), 'TagControl');
const FolderConceptPanel = lazyWithRetry(() => import('./ui/FolderConceptPanel'), 'FolderConceptPanel');
const CaptureInbox = lazyWithRetry(() => import('./ui/CaptureInbox'), 'CaptureInbox');
const shouldShowOnboarding = () => !localStorage.getItem('alcove_onboarded');
const Onboarding = lazyWithRetry(() => import('./ui/Onboarding'), 'Onboarding');
const UnifiedAddModal = lazyWithRetry(() => import('./ui/UnifiedAddModal'), 'UnifiedAddModal');
const ThemePicker = lazyWithRetry(() => import('./ui/ThemePicker'), 'ThemePicker');
const ThemeBuilder = lazyWithRetry(() => import('./ui/ThemeBuilder'), 'ThemeBuilder');
const ShortcutOverlay = lazyWithRetry(() => import('./ui/ShortcutOverlay'), 'ShortcutOverlay');
import { applyTheme, loadSavedTheme, resolveTheme, DEFAULT_THEME_ID, type Theme } from './themes';

// Apply theme before first render (no FOUC)
applyTheme(loadSavedTheme());
import type { DocumentTemplate } from './constants/documentTemplates';
import { WELCOME_DOC_TITLES, welcomeDocContent, welcomeDocTitle } from './constants/welcomeDoc';

// Utils
import { useTranslation } from 'react-i18next';
import { bcp47 } from './i18n';
import { initializePostHog } from "./lib/posthog";

// Fallback shown while a lazy-loaded pad editor's chunk is fetched.
function PadLoading() {
  const { t } = useTranslation();
  return (
    <div style={{
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      height: '100%', color: 'var(--ap-text2)', fontSize: 14,
    }}>
      {t('app.padLoading')}
    </div>
  );
}

function PadLoadError({ message, onRetry }: { message: string; onRetry: () => void }) {
  const { t } = useTranslation();
  return (
    <div role="alert" style={{ display: 'grid', placeContent: 'center', gap: 10, height: '100%', textAlign: 'center' }}>
      <span>{t('app.padLoadError', { message })}</span>
      <button onClick={onRetry}>{t('common.retry')}</button>
    </div>
  );
}

// Providers wrap AppInner so hooks called at its top level (usePadTabs
// error toasts included) are BELOW Toast/Confirm context. When App itself
// rendered the providers, useToast() in those hooks silently no-oped:
// failed pad actions rolled back with no visible feedback in prod.
export default function App() {
  return (
    <ToastProvider>
      <ConfirmProvider>
        <AppInner />
      </ConfirmProvider>
    </ToastProvider>
  );
}

function AppInner() {
  const { t, i18n } = useTranslation();
  const excalidrawLang = bcp47(i18n.language);
  const { config, configError } = useAppConfig();
  const {
    isAuthenticated,
    isLoading: isLoadingAuth,
    isError: isAuthStatusError,
    refetchAuthStatus,
    user,
  } = useAuthStatus();

  const {
    tabs,
    folders, foldersTotal, foldersCursor, foldersLoading, foldersFailed, loadMoreFolders,
    selectedTabId,
    isLoading: isLoadingTabs,
    createNewPadAsync,
    createNewDocumentAsync,
    createDocumentWithTitleAsync,
    createCanvasWithTitleAsync,
    createCanvasFromTemplateAsync,
    createCanvasInFolderAsync,
    createDocumentInFolderAsync,
    createNewKanban,
    createNewDatabase,
    createNewGantt,
    createNewLatex,
    isCreating: isCreatingPad,
    renamePad,
    deletePad,
    duplicatePad,
    deletePadsBulk,
    selectTab,
    updateSharingPolicy,
    updateTheme,
    leaveSharedPad,
    createDailyNote,
    updateTags,
    updateFolder,
    createFolder,
    renameFolder,
    deleteFolder,
    refetchTabs,
  } = usePadTabs(isAuthenticated);

  // Workspace filter (#62, boot paginé 2026-12-20): null = Tous.
  // The dashboard, sidebar and Cmd+K scope their own server pages
  // by workspace_id; the shell-known tabs stay unscoped so the
  // open/selected pad is never closed or hidden by the filter.
  // The former scoped read (GET /api/v1/pads?workspace_id=) shipped
  // every pad id of the workspace at boot -- O(library) again.
  const workspaceScope = useWorkspaceScope();
  const workspaceFiltered = Boolean(workspaceScope);

  const [excalidrawAPI, excalidrawRefCallback] = useCallbackRefState<ExcalidrawImperativeAPI>();
  const [trashOpen, setTrashOpen] = useState(false);
  // Landing view — Alcove ouvre par défaut sur le dashboard "bibliothèque" (grille
  // masonry de tous les pads). L'utilisateur peut basculer via localStorage
  // 'alcove-landing' = 'canvas' pour retomber sur l'ancien comportement (canvas
  // Scratch au boot). L'onboarding a la priorité et est traité séparément.
  const [dashboardOpen, setDashboardOpen] = useState(
    () => !shouldShowOnboarding() && localStorage.getItem('alcove-landing') !== 'canvas',
  );
  const [dashboardInitialView, setDashboardInitialView] = useState<'pads' | 'templates' | 'favorites'>('pads');
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [graphOpen, setGraphOpen] = useState(false);
  const [chatViewOpen, setChatViewOpen] = useState(false);
  // Defaults collapsed on phone-width screens — the sidebar is `position:
  // fixed` at 240px expanded, and the doc content wraps position with
  // `left: sidebarWidth` (see the `app-doc-wrap` divs below), so booting
  // expanded on a ~375px viewport left only ~135px for actual content.
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => window.innerWidth < 768);
  // Phone layout (issue #117): navigation moves to a bottom thumb bar and
  // the content takes the full width — no permanent 52px rail. Tracked
  // live so rotating / resizing across the breakpoint swaps models.
  const [isMobile, setIsMobile] = useState(
    () => typeof window.matchMedia === 'function'
      && window.matchMedia('(max-width: 768px)').matches,
  );
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(max-width: 768px)');
    const onChange = (e: MediaQueryListEvent) => {
      setIsMobile(e.matches);
      // Entering phone width with the drawer open would cover the whole
      // screen; start from the bottom bar instead.
      if (e.matches) setSidebarCollapsed(true);
    };
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);
  // On a phone the expanded sidebar is a drawer over the content: any
  // navigation from it closes it again so the destination is visible.
  const closeDrawerOnMobile = useCallback(() => {
    if (window.innerWidth < 768) setSidebarCollapsed(true);
  }, []);
  const [focusMode, setFocusMode] = useState(false);
  const [pomodoroOpen, setPomodoroOpen] = useState(false);
  const [docTemplateOpen, setDocTemplateOpen] = useState(false);
  const [splitOpen, setSplitOpen] = useState(false);
  const [splitDocId, setSplitDocId] = useState<string | null>(null);
  const [aiOpen, setAiOpen] = useState(false);
  const [commentsOpen, setCommentsOpen] = useState(false);
  // Selection-anchored comments (#73): the pending anchor draft, the
  // thread a highlight click asked to focus, orphan anchors reported
  // by the document pad, and passage-reveal requests from the panel.
  // Each carries its pad id so switching pads never leaks state across.
  const [pendingAnchor, setPendingAnchor] = useState<{
    padId: string; anchor: TextAnchor; highlight: boolean;
  } | null>(null);
  const [focusThread, setFocusThread] = useState<{
    padId: string; threadId: string; nonce: number;
  } | null>(null);
  const [orphanAnchors, setOrphanAnchors] = useState<{
    padId: string; threadIds: string[];
  } | null>(null);
  const [locateThread, setLocateThread] = useState<{
    padId: string; threadId: string; nonce: number;
  } | null>(null);
  const [commentsVersion, setCommentsVersion] = useState(0);
  // Cited summary (#489): its own panel, and a passage-reveal request
  // shaped like a comment TextAnchor so DocumentPad can resolve and
  // reveal a citation the same drift-tolerant way it already does for
  // comment anchors.
  const [citedSummaryOpen, setCitedSummaryOpen] = useState(false);
  // Folder compiler (#500): its own panel, not pad-scoped -- opened
  // from the dashboard's folder filter with that folder pre-selected.
  const [folderCompileOpen, setFolderCompileOpen] = useState(false);
  const [folderCompileFolder, setFolderCompileFolder] = useState<string | undefined>(undefined);
  const [locateCitation, setLocateCitation] = useState<{
    padId: string; anchor: TextAnchor; nonce: number;
  } | null>(null);
  const [aiDocContent, setAiDocContent] = useState<string | undefined>(undefined);
  const [aiContentToInsert, setAiContentToInsert] = useState<string | null>(null);
  const [pendingDocContent, setPendingDocContent] = useState<string | null>(null);
  const [presentationMode, setPresentationMode] = useState(false);
  // Document / kanban presentation (issue #71); canvas uses presentationMode.
  const [padPresentation, setPadPresentation] = useState(false);
  const [quickCaptureOpen, setQuickCaptureOpen] = useState(false);
  const [obsidianImportOpen, setObsidianImportOpen] = useState(false);
  const [recallImportOpen, setRecallImportOpen] = useState(false);
  const [bookmarksImportOpen, setBookmarksImportOpen] = useState(false);
  const [structuredImportKind, setStructuredImportKind] = useState<'docx' | 'pdf' | 'confluence'>();
  const [bookmarkletDialogOpen, setBookmarkletDialogOpen] = useState(false);
  const [addLinkOpen, setAddLinkOpen] = useState(false);
  const [bookmarkletUrl, setBookmarkletUrl] = useState<string | null>(null);
  const [smartResearchOpen, setSmartResearchOpen] = useState(false);
  const [canvasEmpty, setCanvasEmpty] = useState(true);
  // Just-created unnamed canvas: its name field is focused in the
  // guided empty state (Enter validates, Esc keeps the default name
  // and hands the keyboard back to the canvas).
  const [renameNewCanvas, setRenameNewCanvas] = useState<{ id: string; value: string } | null>(null);
  // Cmd+N direct par défaut (#347) : même carte de renommage présélectionnée que
  // la page de dessin, pour le document vierge créé sans dialogue.
  const [renameNewDocument, setRenameNewDocument] = useState<{ id: string; value: string } | null>(null);
  const [onboardingOpen, setOnboardingOpen] = useState(shouldShowOnboarding);
  const [themePickerOpen, setThemePickerOpen] = useState(false);
  const [themeBuilderOpen, setThemeBuilderOpen] = useState(false);
  const [shortcutOpen, setShortcutOpen] = useState(false);
  const [flashcardStudioOpen, setFlashcardStudioOpen] = useState(false);
  const [reviewDashboardOpen, setReviewDashboardOpen] = useState(false);
  const [libraryHealthOpen, setLibraryHealthOpen] = useState(false);
  const [tagControlOpen, setTagControlOpen] = useState(false);
  // #498: the folder whose concept graph panel is open, or null.
  const [folderConceptsFolder, setFolderConceptsFolder] = useState<string | null>(null);
  const [captureInboxOpen, setCaptureInboxOpen] = useState(false);
  const [unifiedAddOpen, setUnifiedAddOpen] = useState(false);
  const [currentThemeId, setCurrentThemeId] = useState(() => loadSavedTheme().id ?? DEFAULT_THEME_ID);
  const activeTheme = resolveTheme(currentThemeId);

  // Canvas colours follow the active paper while Excalidraw's contrast model
  // follows its polarity. CSS disables Excalidraw's old invert filter, so the
  // result stays WYSIWYG and the native grid remains soft like pad.ws.
  // A per-pad theme override opposite to the app polarity uses fixed "paper" colors.
  const canvasColors = useCallback((padTheme?: string) => {
    const wants = padTheme ?? (activeTheme.dark ? 'dark' : 'light');
    if (wants === 'dark') {
      return activeTheme.dark
        ? { bg: canvasPaperColor(activeTheme.vars['--ap-bg0'] ?? '#1e1e2e', true), ink: activeTheme.vars['--ap-text0'] ?? '#cdd6f4', dark: true }
        : { bg: canvasPaperColor('#1e1e2e', true), ink: '#cdd6f4', dark: true };
    }
    return activeTheme.dark
      ? { bg: canvasPaperColor('#f6f7f9', false), ink: '#1f2328', dark: false }
      : { bg: canvasPaperColor(activeTheme.vars['--ap-bg0'] ?? '#eff1f5', false), ink: activeTheme.vars['--ap-text0'] ?? '#4c4f69', dark: false };
  }, [activeTheme]);

  // Derived pad-mode flags — declared here (before the canvas effect below) so
  // that effect can reference `isDocumentMode` without a temporal-dead-zone error.
  const selectedTab = tabs.find(t => t.id === selectedTabId);
  // A sync-block source (#464) is not a library pad, but if one is
  // ever selected directly it opens as the markdown document it is.
  const isDocumentMode = selectedTab?.padType === 'document'
    || selectedTab?.padType === 'sync_block';
  const isKanbanMode = selectedTab?.padType === 'kanban';
  const isGanttMode = selectedTab?.padType === 'gantt';
  const isLatexMode = selectedTab?.padType === 'latex';
  const isDatabaseMode = selectedTab?.padType === 'database';
  // RGAA 8.5: the SPA title follows the open view (pad, dashboard,
  // graph, chat) instead of staying the static index.html value.
  useDocumentTitle(
    dashboardOpen ? t('dashboard.title')
    : graphOpen ? t('sidebar.graph')
    : chatViewOpen ? t('shortcuts.chat')
    : selectedTab?.title,
  );
  const isStructuredMode = isDocumentMode || isKanbanMode || isGanttMode || isLatexMode || isDatabaseMode;
  // Phone title bar (issue #117): with the sidebar drawer closed, an
  // open structured pad showed no title at all on mobile. Rendered as
  // the first row of each structured pad wrap; tapping it opens the
  // file drawer to switch pads. Desktop keeps the sidebar context.
  const mobilePadTitle = isMobile && selectedTab && !dashboardOpen ? (
    <MobilePadTitle
      title={selectedTab.title}
      padType={selectedTab.padType ?? ''}
      onOpenFiles={() => setSidebarCollapsed(false)}
      padId={selectedTab.id}
      ownerId={selectedTab.ownerId}
      {...(user?.id !== undefined ? { currentUserId: user.id } : {})}
    />
  ) : null;
  // Structured pads mount lazily like the canvas (perf lot
  // 2026-12-19): landing on the dashboard used to mount the selected
  // document/kanban underneath it, downloading Monaco (703 KB gzip)
  // before the user opened anything. The latch keeps the pad mounted
  // once seen, so reopening the dashboard over an edit loses nothing.
  const [structuredPadMounted, setStructuredPadMounted] = useState(false);
  useEffect(() => {
    if (isAuthenticated && !dashboardOpen && !onboardingOpen) {
      setStructuredPadMounted(true);
    }
  }, [isAuthenticated, dashboardOpen, onboardingOpen]);
  const {
    data: kanbanData, setData: setKanbanData, error: kanbanLoadError, retry: retryKanbanLoad,
  } = useStructuredPadData<KanbanData>(selectedTabId, isKanbanMode && structuredPadMounted);
  const {
    data: ganttData, setData: setGanttData, error: ganttLoadError, retry: retryGanttLoad,
  } = useStructuredPadData<GanttData>(selectedTabId, isGanttMode && structuredPadMounted);
  const {
    data: databaseData, setData: setDatabaseData, error: databaseLoadError, retry: retryDatabaseLoad,
  } = useStructuredPadData<DatabaseData>(selectedTabId, isDatabaseMode && structuredPadMounted);
  const firstDocTab = tabs.find(t => t.padType === 'document');
  const splitPanelDocId = splitDocId || firstDocTab?.id || null;

  // Lazy Excalidraw (issue #34): the fork is ~4 MB, so it is only fetched
  // when a canvas is actually on screen — an authenticated user looking
  // at a canvas pad (dashboard closed), or the split view. Landing on
  // the dashboard, opening a document/kanban/gantt/database pad, the
  // settings and the sign-in gate never download it. Once loaded it
  // stays mounted (latch) so returning from the dashboard keeps the
  // scene and the collab socket alive, exactly as before. A hand-rolled
  // loader instead of React.lazy so a failed chunk fetch (e.g. stale
  // index.html after a deploy) can be retried without a page reload.
  const canvasWanted = !!isAuthenticated && !isStructuredMode && (!dashboardOpen || splitOpen);
  const [canvasMounted, setCanvasMounted] = useState(false);
  const [CanvasViewComp, setCanvasViewComp] =
    useState<React.ComponentType<CanvasViewProps> | null>(null);
  const [canvasLoadError, setCanvasLoadError] = useState<string | null>(null);
  const [canvasLoadAttempt, setCanvasLoadAttempt] = useState(0);
  useEffect(() => { if (canvasWanted) setCanvasMounted(true); }, [canvasWanted]);
  useEffect(() => {
    if ((!canvasMounted && !canvasWanted) || CanvasViewComp) return;
    let cancelled = false;
    importWithRetry(() => import('./ui/CanvasView'), 'CanvasView')
      .then(m => {
        if (cancelled) return;
        setCanvasViewComp(() => m.default);
        setCanvasLoadError(null);
      })
      .catch((e: unknown) => {
        if (!cancelled) setCanvasLoadError(e instanceof Error ? e.message : String(e));
      });
    return () => { cancelled = true; };
  }, [canvasMounted, canvasWanted, CanvasViewComp, canvasLoadAttempt]);

  // Bookmarklet entry point (chantier #12): `?add=<url>` opens AddFromLink
  // pre-filled and auto-ingesting. Reuses the browser's existing Alcove
  // session cookie — no new auth mechanism needed, unlike a true
  // cross-origin extension call (that's the scoped-down, deliverable-today
  // version of the roadmap's bookmarklet step). The query param is stripped
  // immediately so a page refresh doesn't re-trigger ingestion.
  useEffect(() => {
    if (!isAuthenticated) return;
    const params = new URLSearchParams(window.location.search);
    const addUrl = params.get('add');
    if (!addUrl) return;
    setBookmarkletUrl(addUrl);
    setAddLinkOpen(true);
    params.delete('add');
    const next = params.toString();
    window.history.replaceState({}, '', window.location.pathname + (next ? `?${next}` : ''));
  }, [isAuthenticated]);

  // Single source of truth for the canvas paper/ink. Fires on theme change
  // and pad selection. Only chrome (paper, contrast model, default ink) is
  // updated — existing elements are never recoloured, because updateScene
  // feeds autosave and a "helpful" remap would be persisted into the drawing.
  const previousCanvasInkRef = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (!excalidrawAPI || isDocumentMode) return;
    const tab = tabs.find(tb => tb.id === selectedTabId);
    const { bg, ink, dark } = canvasColors(tab?.theme);
    const current = excalidrawAPI.getAppState();
    excalidrawAPI.updateScene({
      appState: ensureCanvasCollaborators({
        theme: dark ? 'dark' : 'light',
        viewBackgroundColor: bg,
        // Preserve a stroke/fill the user picked; only the theme default
        // ink follows theme/tab switches.
        ...resolveCanvasItemColors(current, ink, previousCanvasInkRef.current),
        collaborators: current.collaborators,
      }),
    });
    previousCanvasInkRef.current = ink;
  }, [currentThemeId, selectedTabId, excalidrawAPI, isDocumentMode, canvasColors, tabs]);

  // Track whether the current canvas has meaningful content. This powers the
  // quiet first-action prompt without intercepting canvas pointer events.
  const canvasEmptyRef = useRef<boolean | null>(null);
  useEffect(() => {
    if (!excalidrawAPI) return;
    // Issue #55: onChange fires per pan/zoom/drag frame. The old check
    // filtered the whole scene (getSceneElements) and setState on every
    // frame; on a 5k+ pad that is pure churn. `some` exits at the first
    // live element and state only flips when emptiness actually changes.
    const sync = (elements: readonly { isDeleted: boolean }[]) => {
      const empty = !elements.some(el => !el.isDeleted);
      if (canvasEmptyRef.current !== empty) {
        canvasEmptyRef.current = empty;
        setCanvasEmpty(empty);
      }
    };
    sync(excalidrawAPI.getSceneElementsIncludingDeleted());
    return excalidrawAPI.onChange(sync);
  }, [excalidrawAPI]);

  // Touch drawing stays drawing: on a coarse pointer (finger), picking
  // the pencil locks it, so touch-drag draws stroke after stroke
  // without re-activating the tool and a stray tap never drops into
  // selection/pan. Selection and the hand tool remain one explicit
  // toolbar tap away; unlocking via the padlock also lands on
  // selection (fork behaviour), so this never fights the user.
  // Desktop (fine pointer) keeps upstream tool behaviour untouched.
  useEffect(() => {
    if (!excalidrawAPI) return;
    if (!window.matchMedia?.('(pointer: coarse)').matches) return;
    return excalidrawAPI.onChange((_elements, appState) => {
      const tool = appState?.activeTool as { type?: string; locked?: boolean } | undefined;
      if (tool?.type === 'freedraw' && !tool.locked) {
        excalidrawAPI.setActiveTool({ type: 'freedraw', locked: true });
      }
    });
  }, [excalidrawAPI]);

  // A freshly created blank drawing page opens ready to draw: the
  // pencil (freedraw) tool is preselected instead of selection, so
  // the first gesture on the page is a stroke, not a hunt for a tool.
  // Locked, so the pencil stays active stroke after stroke: without
  // the lock, a tap that creates no element (or any finalised shape)
  // drops back to selection and the next touch selects/pans instead
  // of drawing. Panning stays available, but only by explicitly
  // picking the hand tool (or unlocking via the toolbar padlock).
  useEffect(() => {
    if (!excalidrawAPI || !renameNewCanvas || renameNewCanvas.id !== selectedTabId) return;
    // The pad scene load (updateScene with the stored appState) lands
    // after creation and resets the tool to selection, so re-apply
    // over the load window while the rename card is up.
    const apply = () => excalidrawAPI.setActiveTool({ type: 'freedraw', locked: true });
    apply();
    const timers = [400, 1200].map(ms => setTimeout(apply, ms));
    return () => timers.forEach(clearTimeout);
  }, [excalidrawAPI, renameNewCanvas, selectedTabId]);

  // Canvas consultation on a phone (issue #117): a canvas composed on
  // desktop opens wherever the last session left the viewport, often on
  // empty grid with the content off-screen. On phone widths, fit the
  // content once per pad opening so the drawing is readable immediately;
  // pan/pinch afterwards is untouched. The delay lets usePad finish
  // loading the scene; the ref keeps later re-renders from re-fitting
  // over a viewport the user has already moved.
  const fittedCanvasRef = useRef<string | null>(null);
  useEffect(() => {
    if (!isMobile || !excalidrawAPI || isStructuredMode || !selectedTabId) return;
    if (fittedCanvasRef.current === selectedTabId) return;
    const fit = () => {
      if (fittedCanvasRef.current === selectedTabId) return;
      const elements = excalidrawAPI.getSceneElements();
      if (elements.length === 0) return;
      fittedCanvasRef.current = selectedTabId;
      excalidrawAPI.scrollToContent(elements, { fitToViewport: true });
    };
    // Two attempts: the scene may still be loading at the first one.
    const ids = [setTimeout(fit, 700), setTimeout(fit, 2000)];
    return () => ids.forEach(clearTimeout);
  }, [isMobile, excalidrawAPI, isStructuredMode, selectedTabId]);

  // Load canvas pad data whenever selectedTabId changes (replaces the usePad in Tabs.tsx)
  usePad(
    isStructuredMode ? null : selectedTabId,
    excalidrawAPI,
    canvasColors(selectedTab?.theme),
  );

  // Auto-collapse sidebar in canvas mode so Excalidraw panels have full viewport
  useEffect(() => {
    // On phone-width screens the file sidebar is a slide-over drawer. Keep it
    // closed when opening a structured pad so it cannot cover the editor.
    setSidebarCollapsed(!isStructuredMode || window.innerWidth < 768);
  }, [isStructuredMode]);

  // Offline reading (issue #53): honest banner while offline; on a real
  // reconnect, resync the pad list and open canvas pad from the network
  // instead of trusting reads the service worker served from cache.
  // Conflicts still surface through the existing 409 save paths.
  const queryClient = useQueryClient();
  const { isOffline } = useNetworkStatus(() => {
    void queryClient.invalidateQueries({ queryKey: ['padTabs'] });
    void queryClient.invalidateQueries({ queryKey: ['pad'] });
  });

  // Blank canvas, then focused rename in the guided empty state.
  const createBlankCanvas = async () => {
    // The new canvas must be what the user sees (and can rename /
    // draw on), even when creation started from the dashboard.
    setDashboardOpen(false);
    const tab = await createNewPadAsync();
    if (tab) setRenameNewCanvas({ id: tab.id, value: tab.title });
    return tab;
  };

  // #346: "Page de dessin vierge ici" / "Nouveau document ici"
  // from a folder (or a filed pad): born in that folder and its
  // home workspace, opened at once, rename preselected for the
  // drawing page exactly like the root gesture.
  const createBlankCanvasInFolder = async (folder: string, workspaceId?: string | null) => {
    setDashboardOpen(false);
    closeDrawerOnMobile();
    const tab = await createCanvasInFolderAsync(folder, workspaceId);
    if (tab) setRenameNewCanvas({ id: tab.id, value: tab.title });
    return tab;
  };

  const createDocumentInFolder = async (folder: string, workspaceId?: string | null) => {
    setDashboardOpen(false);
    closeDrawerOnMobile();
    return createDocumentInFolderAsync(folder, workspaceId);
  };

  const handleCreateFromTemplate = async (template: CanvasTemplate) => {
    setDashboardOpen(false);
    if (template.id === 'blank' || !template.elements.length) {
      await createBlankCanvas();
      return;
    }
    // The template scene rides the creation request and is stored
    // server-side in the same round trip: the pad opens already
    // composed, with no delayed updateScene that could overwrite
    // the user's first strokes (or lose to autosave).
    await createCanvasFromTemplateAsync(t(template.titleKey, { defaultValue: template.name }), {
      elements: template.elements,
      files: {},
      appState: template.appState || {},
    });
  };

  const handleSelectUserTemplate = (tpl: { content: string }) => {
    setDocTemplateOpen(false);
    setDashboardOpen(false);
    setPendingDocContent(tpl.content);
    createNewDocumentAsync().then(tab => {
      if (!tab) return;
      apiFetch(`/api/pad/${tab.id}/doc`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content: tpl.content, format: 'markdown' }),
      }).catch(console.error);
    });
  };

  const handleNewNoteFromTemplate = (template: DocumentTemplate) => {
    setDocTemplateOpen(false);
    setDashboardOpen(false);
    const content = template.content();
    if (!content) {
      createNewDocumentAsync();
      return;
    }
    // Set pendingDocContent BEFORE the pad is selected so DocumentPad uses it on first load
    setPendingDocContent(content);
    createNewDocumentAsync().then(tab => {
      if (!tab) return;
      // Also persist to backend (fire-and-forget — DocumentPad already has the content)
      apiFetch(`/api/pad/${tab.id}/doc`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content, format: 'markdown' }),
      }).catch(console.error);
    });
  };

  // Starter-pad gallery (#57): one-click clone server-side, then open the
  // fresh copy. Throws on failure so the gallery can show the error inline
  // instead of closing on a pad that was never created.
  const handleCloneStarterTemplate = async (
    template: StarterTemplate, options?: CloneStarterOptions,
  ) => {
    const resp = await apiFetch(`/api/templates/${template.id}/clone`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        locale: i18n.language,
        // {{date}}/{{heure}} in the user's local time, not the
        // container's UTC clock (#469); omitted when unnamed, the
        // server then falls back to Europe/Paris.
        timezone: browserTimeZone(),
        title: options?.title,
        variables: options?.variables ?? {},
      }),
    });
    if (!resp.ok) throw new Error(`clone failed: ${resp.status}`);
    const body = await resp.json() as { pad: { id: string } };
    setDashboardOpen(false);
    await refetchTabs();
    selectTab(body.pad.id);
  };

  // Seed the "Guide Alcove" pad — a living cheat-sheet created once on first
  // launch (from the Onboarding). It stays in the pad list, editable, so the
  // app's hidden syntax (wikilinks, callouts, flashcards…) is discoverable.
  const seedWelcomeGuide = useCallback(async ({ open }: { open: boolean }) => {
    if (localStorage.getItem('alcove_welcome_seeded')) {
      if (open) {
        const existing = tabs.find(t => (WELCOME_DOC_TITLES as readonly string[]).includes(t.title));
        if (existing) selectTab(existing.id);
      }
      return;
    }
    localStorage.setItem('alcove_welcome_seeded', '1');
    if (open) setPendingDocContent(welcomeDocContent());
    try {
      const tab = await createNewDocumentAsync();
      if (!tab) return;
      // Sequence, don't race: /doc's save() rewrites the whole row (incl.
      // display_name), so the rename MUST land after the content save — fire
      // them concurrently and the doc save clobbers the title back to default.
      await apiFetch(`/api/pad/${tab.id}/doc`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content: welcomeDocContent(), format: 'markdown' }),
      });
      await apiFetch(`/api/pad/${tab.id}/rename`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ display_name: welcomeDocTitle() }),
      });
      refetchTabs();
      if (open) selectTab(tab.id);
    } catch (e) {
      console.error('[alcove] Welcome guide seeding failed:', e);
    }
  }, [tabs, createNewDocumentAsync, refetchTabs, selectTab]);

  const handleToggleGrid = () => {
    if (!excalidrawAPI || isDocumentMode) return;
    const current = excalidrawAPI.getAppState();
    excalidrawAPI.updateScene({ appState: { gridModeEnabled: !current.gridModeEnabled } });
  };

  // Dashboard card thumbnail for canvas pads. Unlike the structured pad
  // types (kanban/gantt/database each have one debounced save() call site
  // to hook), canvas content is persisted through the Yjs collab layer —
  // there's no single "just saved" moment in the React tree to react to.
  // A 30s interval while a canvas tab is open is the pragmatic equivalent;
  // snapshotCanvasPad throttles internally too, so this is just the timer
  // that drives it.
  useEffect(() => {
    if (!excalidrawAPI || isStructuredMode || !selectedTabId) return;
    const id = setInterval(() => {
      void snapshotCanvasPad(selectedTabId, excalidrawAPI);
    }, 30_000);
    // Also catch a quick edit-then-switch-away without waiting for the next
    // tick — the internal throttle means this never fires more than once
    // per 30s per pad regardless of how often the effect re-runs.
    return () => {
      clearInterval(id);
      void snapshotCanvasPad(selectedTabId, excalidrawAPI);
    };
  }, [excalidrawAPI, isStructuredMode, selectedTabId]);

  const exportCanvasPng = async () => {
    if (!excalidrawAPI || isDocumentMode) return;
    try {
      const { exportToBlob } = await import('@atyrode/excalidraw');
      const blob = await exportToBlob({
        elements: excalidrawAPI.getSceneElements(),
        appState: excalidrawAPI.getAppState(),
        files: excalidrawAPI.getFiles(),
        mimeType: 'image/png',
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      const tab = tabs.find(t => t.id === selectedTabId);
      a.href = url; a.download = `${tab?.title || 'canvas'}.png`; a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      console.error('[alcove] Export PNG failed:', e);
    }
  };

  useKeyboardShortcuts({
    onNewPad: () => {
      if (!isAuthenticated) return;
      runCmdN({
        direct: isCmdNDirectEnabled(),
        openTemplateDialog: () => { beginCreationFlow('keyboard'); setDocTemplateOpen(true); },
        recordDirectCreation: () => recordCreation('keyboard', 'document'),
        createBlankDocument: () => {
          closeGlobalViews();
          void createNewDocumentAsync().then(tab => {
            if (tab) setRenameNewDocument({ id: tab.id, value: tab.title });
          });
        },
      });
    },
    onNewDrawing: () => { if (isAuthenticated) { recordCreation('keyboard', 'drawing'); closeGlobalViews(); void createBlankCanvas(); } },
    onSearch: () => { if (isAuthenticated) { if (!commandPaletteOpen) beginCreationFlow('command-palette'); else abandonCreationFlow(); setCommandPaletteOpen(v => !v); } },
    onDashboard: () => { if (isAuthenticated) setDashboardOpen(v => !v); },
    onToggleGrid: handleToggleGrid,
    onCommandPalette: () => { if (isAuthenticated) { if (!commandPaletteOpen) beginCreationFlow('command-palette'); else abandonCreationFlow(); setCommandPaletteOpen(v => !v); } },
    onDailyNote: () => { if (isAuthenticated) { recordCreation('keyboard', 'daily'); createDailyNote(); } },
    onGraph: () => { if (isAuthenticated) setGraphOpen(v => !v); },
    onToggleSidebar: () => setSidebarCollapsed(v => !v),
    onFocusMode: () => { if (isDocumentMode) setFocusMode(v => !v); },
    onQuickCapture: () => { if (isAuthenticated) setQuickCaptureOpen(true); },
    onShortcuts: () => setShortcutOpen(v => !v),
    onHome: () => { if (isAuthenticated) { setDashboardInitialView('pads'); setDashboardOpen(v => !v); } },
    onUnifiedAdd: () => { if (isAuthenticated) { if (!unifiedAddOpen) beginCreationFlow('add-modal'); else abandonCreationFlow(); setUnifiedAddOpen(v => !v); } },
    onChat: () => { if (isAuthenticated) setChatViewOpen(v => !v); },
    onWorkspaceSwitcher: () => { if (isAuthenticated) window.dispatchEvent(new CustomEvent('alcove:workspace-switcher')); },
  });

  // Escape exits focus mode
  useEffect(() => {
    const handler = (e: KeyboardEvent) => { if (e.key === 'Escape' && focusMode) setFocusMode(false); };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [focusMode]);

  useEffect(() => {
    if (!config?.devMode && config?.posthogKey && config?.posthogHost) {
      initializePostHog({ posthogKey: config.posthogKey, posthogHost: config.posthogHost });
    } else if (configError) {
      console.error('[alcove] Failed to load app config:', configError);
    }
  }, [config, configError]);

  // Single navigation column (issue #23): 264px expanded, 58px icon rail
  // collapsed. Full-screen views offset via --ap-nav-width. On phones the
  // rail is replaced by the bottom bar (issue #117), so content offsets
  // drop to zero and reclaim the full width.
  const sidebarWidth = focusMode || isMobile ? 0 : (sidebarCollapsed ? 58 : 264);
  useEffect(() => {
    document.documentElement.style.setProperty('--ap-nav-width', `${sidebarWidth}px`);
  }, [sidebarWidth]);

  const closeGlobalViews = () => {
    setDashboardOpen(false);
    setGraphOpen(false);
    setChatViewOpen(false);
    setReviewDashboardOpen(false);
    setTrashOpen(false);
  };

  // Opening a pad from a global surface (⌘K, Flashcard Studio, library
  // health) must reveal the pad: selecting it behind the still-open
  // dashboard looked like the click did nothing.
  // Keyboard journey (issue #33): opening a pad used to drop focus on
  // <body> — the editor sat ~80 Tab stops away and the first kanban
  // card ~38. An explicit open now lands focus in the pad itself:
  // the Monaco editor for documents (type immediately), the main
  // region otherwise (Tab then walks the pad, not the sidebar).
  // Desktop only: on touch, focusing the editor would pop the virtual
  // keyboard over a pad the user only wanted to read.
  const pendingPadFocusRef = useRef<string | null>(null);
  const requestPadFocus = (id: string) => {
    if (window.innerWidth < 768) return;
    if (!window.matchMedia('(pointer: fine)').matches) return;
    pendingPadFocusRef.current = id;
  };
  useEffect(() => {
    if (!pendingPadFocusRef.current || pendingPadFocusRef.current !== selectedTabId) return;
    const padType = tabs.find(t => t.id === selectedTabId)?.padType;
    let cancelled = false;
    const deadline = Date.now() + 3000;
    const tryFocus = () => {
      if (cancelled || pendingPadFocusRef.current !== selectedTabId) return;
      // Never steal focus the user has already placed deliberately
      // (sidebar filter, a dialog…): only rescue a dropped focus.
      const active = document.activeElement;
      const dropped = !active || active === document.body
        || active.classList.contains('skip-link')
        || !!active.closest('#main-content');
      if (!dropped) { pendingPadFocusRef.current = null; return; }
      const main = document.getElementById('main-content');
      if (padType === 'document' || padType === 'latex') {
        // Monaco mounts after the pad data loads; wait for it instead
        // of parking focus on <main> and leaving the editor unfocused.
        const editor = main?.querySelector<HTMLElement>(
          '.monaco-editor .native-edit-context, .monaco-editor textarea');
        if (editor) {
          editor.focus();
          pendingPadFocusRef.current = null;
          return;
        }
        if (Date.now() < deadline) { window.setTimeout(tryFocus, 60); return; }
      }
      main?.focus();
      pendingPadFocusRef.current = null;
    };
    const timer = window.setTimeout(tryFocus, 30);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [selectedTabId, tabs]);

  const selectPadAndCloseGlobalViews = (id: string, tab?: (typeof tabs)[number]) => {
    selectTab(id, tab);
    closeGlobalViews();
    requestPadFocus(id);
  };

  // Account/settings/export are personal-data surfaces: never offered in
  // the public read-only demo (config must be known, so they cannot flash
  // in before demoMode resolves) nor signed out.
  const canManageAccount = !!isAuthenticated && !!config && !config.demoMode;
  const openAccount = () => { setAccountOpen(true); closeDrawerOnMobile(); };
  const openSettings = () => { setSettingsOpen(true); closeDrawerOnMobile(); };
  // Same full-archive download as the Excalidraw menu item.
  const exportAllZip = () => {
    const a = document.createElement('a');
    a.href = '/api/pad/export/zip';
    a.download = 'alcove-export.zip';
    a.click();
    closeDrawerOnMobile();
  };

  return (
    <>
      {isAuthenticated && user?.id && <ListenQueueDialog key={user.id} user={user.id} />}
      {/* Skip link: first tab stop, jumps past the sidebar (dozens of
          stops) straight to the pad content. Visible only on focus. */}
      <a className="skip-link" href="#main-content">{t('nav.skipToContent')}</a>
      {config?.demoMode && (
        <div
          role="status"
          style={{
            position: 'fixed', left: '50%', bottom: 'calc(16px + var(--ap-bottom-nav-h, 0px))', transform: 'translateX(-50%)',
            zIndex: 9999, padding: '8px 14px', borderRadius: 999,
            background: 'var(--ap-accent)', color: 'var(--ap-on-accent, #fff)',
            fontSize: 13, fontWeight: 600, boxShadow: '0 4px 24px rgba(0,0,0,.25)',
            pointerEvents: 'none', whiteSpace: 'nowrap',
          }}
        >
          {t('demo.banner')}
        </div>
      )}
      {/* Navigation unique : destinations globales + fichiers, une colonne. */}
      {!focusMode && <PadSidebar
        bannerEditing={!!config && !config.demoMode}
        nav={{
          active: dashboardOpen ? (dashboardInitialView === 'favorites' ? 'favorites' : 'home') : trashOpen ? 'trash' : graphOpen ? 'graph' : chatViewOpen ? 'chat' : reviewDashboardOpen ? 'review' : commandPaletteOpen ? 'search' : null,
          onHome: () => { closeGlobalViews(); setDashboardInitialView('pads'); setDashboardOpen(true); closeDrawerOnMobile(); },
          onSearch: () => { beginCreationFlow('command-palette'); setCommandPaletteOpen(true); closeDrawerOnMobile(); },
          onChat: () => { closeGlobalViews(); setChatViewOpen(true); closeDrawerOnMobile(); },
          onGraph: () => { closeGlobalViews(); setGraphOpen(true); closeDrawerOnMobile(); },
          onReview: () => { closeGlobalViews(); setReviewDashboardOpen(true); closeDrawerOnMobile(); },
          onFavorites: () => { closeGlobalViews(); setDashboardInitialView('favorites'); setDashboardOpen(true); closeDrawerOnMobile(); },
          ...(isAuthenticated ? { onTrash: () => { closeGlobalViews(); setTrashOpen(true); closeDrawerOnMobile(); } } : {}),
          ...(canManageAccount ? { onAccount: openAccount, onSettings: openSettings, onExportZip: exportAllZip } : {}),
          onAdd: () => { setUnifiedAddOpen(true); closeDrawerOnMobile(); },
          onTheme: () => { setThemePickerOpen(true); closeDrawerOnMobile(); },
        }}
        tabs={tabs}
        workspaceFiltered={workspaceFiltered}
        onShowAllWorkspaces={() => setWorkspaceScope(null)}
        folders={folders}
        folderPage={{ foldersTotal, foldersCursor, foldersLoading, foldersFailed, loadMoreFolders }}
        selectedTabId={selectedTabId ?? ''}
        isAuthenticated={isAuthenticated ?? false}
        isCreatingPad={isCreatingPad}
        {...(user?.id !== undefined ? { currentUserId: user.id } : {})}
        onSelectPad={(id, tab) => { selectTab(id, tab); closeGlobalViews(); closeDrawerOnMobile(); requestPadFocus(id); }}
        onNewNote={() => { setDocTemplateOpen(true); return Promise.resolve(null); }}
        onNewCanvas={createBlankCanvas}
        onNewCanvasInFolder={createBlankCanvasInFolder}
        onNewDocumentInFolder={createDocumentInFolder}
        onNewKanban={() => createNewKanban()}
        onNewGantt={() => createNewGantt()}
        onNewDatabase={() => createNewDatabase()}
        onDailyNote={createDailyNote}
        onRename={renamePad}
        onDelete={deletePad}
        onDuplicate={(padId, displayName) => { void duplicatePad(padId, displayName); }}
        onDeleteBulk={deletePadsBulk}
        onLeaveSharedPad={leaveSharedPad}
        onUpdateSharingPolicy={updateSharingPolicy}
        onUpdateTheme={updateTheme}
        onUpdateTags={updateTags}
        onUpdateFolder={updateFolder}
        onCreateFolder={createFolder}
        onRenameFolder={renameFolder}
        onDeleteFolder={deleteFolder}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed(v => !v)}
        onTogglePomodoro={() => setPomodoroOpen(v => !v)}
        pomodoroActive={pomodoroOpen}
        {...(!isDocumentMode ? { onToggleSplit: () => setSplitOpen(v => !v) } : {})}
        splitActive={splitOpen}
        onToggleAI={() => setAiOpen(v => !v)}
        aiActive={aiOpen}
        onShortcuts={() => setShortcutOpen(v => !v)}
        onQuickCapture={() => setQuickCaptureOpen(true)}
        onImportObsidian={() => setObsidianImportOpen(true)}
        onAddFromLink={() => setAddLinkOpen(true)}
        onSmartResearch={() => setSmartResearchOpen(true)}
        onFlashcardStudio={() => setFlashcardStudioOpen(true)}
        onReviewDashboard={() => setReviewDashboardOpen(true)}
        onLibraryHealth={() => setLibraryHealthOpen(true)}
        onTagControl={() => setTagControlOpen(true)}
        onFolderConcepts={(folder) => setFolderConceptsFolder(folder)}
        onCaptureInbox={() => setCaptureInboxOpen(true)}
        onNewLatex={() => createNewLatex()}
      />}

      <main id="main-content" tabIndex={-1}>
      {/* ── Canvas — position:fixed inset:0, always full viewport so Excalidraw pointer math is correct ── */}
      <div
        className="app-canvas-wrap"
        style={{ display: isStructuredMode ? 'none' : undefined }}
      >
        <CanvasErrorBoundary onOpenLibrary={() => {
          closeGlobalViews();
          setDashboardInitialView('pads');
          setDashboardOpen(true);
        }}>
        {CanvasViewComp ? (
          <CanvasViewComp
            excalidrawAPI={excalidrawAPI}
            excalidrawRefCallback={excalidrawRefCallback}
            langCode={excalidrawLang}
            user={user}
            isAuthenticated={isAuthenticated}
            isLoadingAuth={isLoadingAuth}
            padId={selectedTabId}
            canvasColors={canvasColors(selectedTab?.theme)}
            onOpenDashboard={() => setDashboardOpen(true)}
            onNewDocument={() => createNewDocumentAsync()}
            onNewCanvas={() => { void createBlankCanvas(); }}
            onCommandPalette={() => { beginCreationFlow('command-palette'); setCommandPaletteOpen(true); }}
            onDailyNote={() => createDailyNote()}
            onGraph={() => setGraphOpen(true)}
            onChat={() => setChatViewOpen(true)}
            onPresent={() => setPresentationMode(true)}
            onExportPng={exportCanvasPng}
          />
        ) : canvasLoadError ? (
          <PadLoadError
            message={canvasLoadError}
            onRetry={() => { setCanvasLoadError(null); setCanvasLoadAttempt(a => a + 1); }}
          />
        ) : (canvasMounted || canvasWanted) ? (
          <PadLoading />
        ) : null}
        </CanvasErrorBoundary>
        {excalidrawAPI && canvasEmpty && isAuthenticated && !dashboardOpen && !onboardingOpen && (
          <div className="canvas-empty" aria-live="polite">
            <div className="canvas-empty__mark"><AlcoveArch size={36} /></div>
            <div className="canvas-empty__title">{t('canvas.emptyTitle')}</div>
            <div className="canvas-empty__subtitle">{t('canvas.emptySubtitle')}</div>
            {renameNewCanvas && renameNewCanvas.id === selectedTabId && (
              <div className="canvas-empty__rename">
                <input
                  autoFocus
                  value={renameNewCanvas.value}
                  aria-label={t('canvas.renameNew')}
                  maxLength={100}
                  onFocus={e => e.target.select()}
                  onChange={e => setRenameNewCanvas({ id: renameNewCanvas.id, value: e.target.value })}
                  onKeyDown={e => {
                    if (e.key === 'Enter') {
                      e.preventDefault();
                      const name = renameNewCanvas.value.trim();
                      if (name) renamePad({ padId: renameNewCanvas.id, newName: name });
                      setRenameNewCanvas(null);
                    } else if (e.key === 'Escape') {
                      e.preventDefault();
                      e.stopPropagation();
                      setRenameNewCanvas(null);
                    }
                  }}
                />
                <span>{t('canvas.renameHint')}</span>
              </div>
            )}
            <div className="canvas-empty__actions">
              <button onClick={() => { setRenameNewCanvas(null); excalidrawAPI.setActiveTool({ type: 'freedraw', locked: true }); }}><PenLine size={15} />{t('canvas.drawNow')}</button>
              <button onClick={() => { beginCreationFlow('template-dialog'); setDocTemplateOpen(true); }}><FilePlus2 size={15} />{t('canvas.newNote')}</button>
              <button onClick={() => { setDashboardInitialView('templates'); setDashboardOpen(true); }}><LayoutTemplate size={15} />{t('canvas.useTemplate')}</button>
            </div>
          </div>
        )}
      </div>

      {/* Sign-in gate: standalone overlay, shown without loading the
          canvas chunk (issue #34). */}
      {!isLoadingAuth && isAuthenticated === false && !isAuthStatusError && <AuthDialog />}
      {!isLoadingAuth && isAuthStatusError && isAuthenticated !== true && (
        <AuthDialog
          verificationUnavailable
          onRetryVerification={() => { void refetchAuthStatus(); }}
        />
      )}

      {/* ── Document pad — slides right of sidebar ── */}
      {isDocumentMode && structuredPadMounted && (
        <div className="app-doc-wrap" style={{ left: focusMode ? 0 : sidebarWidth }}>{mobilePadTitle}
          {renameNewDocument && renameNewDocument.id === selectedTabId && (
            <div className="doc-rename-new" data-testid="rename-new-document">
              <input
                autoFocus
                value={renameNewDocument.value}
                aria-label={t('create.renameNewDocument')}
                maxLength={100}
                onFocus={e => e.target.select()}
                onChange={e => setRenameNewDocument({ id: renameNewDocument.id, value: e.target.value })}
                onKeyDown={e => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    const name = renameNewDocument.value.trim();
                    if (name) renamePad({ padId: renameNewDocument.id, newName: name });
                    setRenameNewDocument(null);
                  } else if (e.key === 'Escape') {
                    e.preventDefault();
                    e.stopPropagation();
                    setRenameNewDocument(null);
                  }
                }}
              />
              <span>{t('create.renameNewDocumentHint')}</span>
            </div>
          )}
          <Suspense fallback={<PadLoading />}>
            <DocumentPad
              padId={selectedTabId}
              {...(selectedTab?.theme !== undefined ? { theme: selectedTab.theme } : {})}
              globalThemeDark={activeTheme.dark}
              tabs={tabs}
              onSelectPad={selectTab}
              focusMode={focusMode}
              onToggleFocus={() => setFocusMode(v => !v)}
              onPresent={() => setPadPresentation(true)}
              pendingContent={pendingDocContent}
              onContentLoaded={() => setPendingDocContent(null)}
              onContentChange={setAiDocContent}
              contentToAppend={aiContentToInsert}
              onContentAppended={() => setAiContentToInsert(null)}
              onRequestCommentAnchor={(anchor, highlight = false) => {
                if (!selectedTabId) return;
                setFocusThread(null);
                setPendingAnchor({ padId: selectedTabId, anchor, highlight });
                setCommentsOpen(true);
              }}
              onOpenCommentThread={(threadId) => {
                if (!selectedTabId) return;
                setPendingAnchor(null);
                setFocusThread({ padId: selectedTabId, threadId, nonce: Date.now() });
                setCommentsOpen(true);
              }}
              commentsVersion={commentsVersion}
              locateThreadRequest={
                locateThread && locateThread.padId === selectedTabId
                  ? { threadId: locateThread.threadId, nonce: locateThread.nonce }
                  : null
              }
              locateCitationRequest={
                locateCitation && locateCitation.padId === selectedTabId
                  ? { anchor: locateCitation.anchor, nonce: locateCitation.nonce }
                  : null
              }
              onAnchorOrphansChange={(threadIds) => {
                if (selectedTabId) setOrphanAnchors({ padId: selectedTabId, threadIds });
              }}
              {...(selectedTab?.sourceUrl !== undefined ? { sourceUrl: selectedTab.sourceUrl } : {})}
            />
          </Suspense>
        </div>
      )}

      {/* ── Kanban pad ── */}
      {isKanbanMode && structuredPadMounted && selectedTabId && (
        <div className="app-doc-wrap" style={{ left: sidebarWidth }}>{mobilePadTitle}
          {kanbanData && (
            <button
              type="button"
              className="kanban-present-btn"
              onClick={() => setPadPresentation(true)}
              title={t('canvas.presentation')}
              aria-label={t('canvas.presentation')}
            >
              <Play size={15} aria-hidden="true" />
            </button>
          )}
          {kanbanData
            ? <Suspense fallback={<PadLoading />}><KanbanPad padId={selectedTabId} data={kanbanData} onDataChange={setKanbanData} /></Suspense>
            : kanbanLoadError ? <PadLoadError message={kanbanLoadError} onRetry={retryKanbanLoad} /> : <PadLoading />
          }
        </div>
      )}

      {/* ── Gantt pad ── */}
      {isGanttMode && structuredPadMounted && selectedTabId && (
        <div className="app-doc-wrap" style={{ left: sidebarWidth }}>{mobilePadTitle}
          {ganttData
            ? <Suspense fallback={<PadLoading />}><GanttPad padId={selectedTabId} data={ganttData} onDataChange={setGanttData} /></Suspense>
            : ganttLoadError ? <PadLoadError message={ganttLoadError} onRetry={retryGanttLoad} /> : <PadLoading />
          }
        </div>
      )}

      {/* ── Database pad (Table + Board views) ── */}
      {isDatabaseMode && structuredPadMounted && selectedTabId && (
        <div className="app-doc-wrap" style={{ left: sidebarWidth }}>{mobilePadTitle}
          {databaseData
            ? <Suspense fallback={<PadLoading />}><DatabasePad padId={selectedTabId} data={databaseData} onDataChange={setDatabaseData} /></Suspense>
            : databaseLoadError ? <PadLoadError message={databaseLoadError} onRetry={retryDatabaseLoad} /> : <PadLoading />
          }
        </div>
      )}

      {/* ── LaTeX pad (rendered as DocumentPad with latex format) ── */}
      {isLatexMode && structuredPadMounted && selectedTabId && (
        <div className="app-doc-wrap" style={{ left: sidebarWidth }}>{mobilePadTitle}
          <Suspense fallback={<PadLoading />}>
            <DocumentPad
              padId={selectedTabId}
              format="latex"
              {...(selectedTab?.theme !== undefined ? { theme: selectedTab.theme } : {})}
              globalThemeDark={activeTheme.dark}
            />
          </Suspense>
        </div>
      )}
      </main>

      {/* ── Ruler — floats over canvas, below sidebar ── */}
      {excalidrawAPI && !isStructuredMode && (
        <div style={{ position: 'fixed', inset: 0, zIndex: 10, pointerEvents: 'none' }}>
          <div style={{ pointerEvents: 'auto' }}>
            <RulerPanel excalidrawAPI={excalidrawAPI} />
          </div>
        </div>
      )}

      {/* ── Presentation mode overlay ── */}
      {presentationMode && excalidrawAPI && (
        <Suspense fallback={null}><PresentationMode
          excalidrawAPI={excalidrawAPI}
          onClose={() => setPresentationMode(false)}
        /></Suspense>
      )}

      {/* ── Document / kanban presentation overlay (issue #71) ── */}
      {padPresentation && (isDocumentMode || isKanbanMode) && (
        <Suspense fallback={null}>
          <PadPresentationWithSlides
            title={selectedTab?.title ?? ''}
            isKanban={isKanbanMode}
            documentContent={aiDocContent ?? ''}
            kanbanData={kanbanData ?? null}
            onClose={() => setPadPresentation(false)}
          />
        </Suspense>
      )}

      {/* ── Canvas PNG export button ── */}

      {/* ── Pomodoro timer ── */}
      {pomodoroOpen && <Suspense fallback={null}><PomodoroTimer onClose={() => setPomodoroOpen(false)} /></Suspense>}

      {/* ── Split doc panel (canvas + doc side by side) ── */}
      {splitOpen && !isDocumentMode && splitPanelDocId && (
        <Suspense fallback={<PadLoading />}>
          <SplitDocPanel
            tabs={tabs}
            docTabId={splitPanelDocId}
            onChangeDoc={setSplitDocId}
            onClose={() => setSplitOpen(false)}
          />
        </Suspense>
      )}

      {/* ── AI Panel ── */}
      {aiOpen && isAuthenticated && (
        <Suspense fallback={null}><AIPanel
          onClose={() => setAiOpen(false)}
          {...(selectedTabId ? { padId: selectedTabId } : {})}
          {...(isDocumentMode && aiDocContent !== undefined ? { docContext: aiDocContent } : {})}
          {...(selectedTab?.title !== undefined ? { padTitle: selectedTab.title } : {})}
          padTitles={tabs.map(t => t.title)}
          {...(isDocumentMode && selectedTabId
            ? { onSuggestTags: (tags: string[]) => updateTags({ padId: selectedTabId, tags }) }
            : {})}
          {...(isDocumentMode ? { onInsertContent: (content: string) => setAiContentToInsert(content) } : {})}
          {...(isDocumentMode && selectedTabId
            ? { onOpenCitedSummary: () => { setAiOpen(false); setCitedSummaryOpen(true); } }
            : {})}
        /></Suspense>
      )}

      {/* ── Cited summary (#489): its own panel, sibling to comments ── */}
      {citedSummaryOpen && isAuthenticated && isDocumentMode && selectedTabId && (
        <Suspense fallback={null}>
          <CitedSummaryPanel
            padId={selectedTabId}
            docContext={aiDocContent ?? ''}
            onClose={() => setCitedSummaryOpen(false)}
            onLocateCitation={(citation) => setLocateCitation({
              padId: selectedTabId,
              anchor: { quote: citation.quote, prefix: citation.prefix, suffix: citation.suffix, start: citation.start, end: citation.end },
              nonce: Date.now(),
            })}
          />
        </Suspense>
      )}

      {/* ── Folder compiler (#500): not pad-scoped, its own panel ── */}
      {folderCompileOpen && isAuthenticated && (
        <Suspense fallback={null}>
          <FolderCompilePanel
            initialFolder={folderCompileFolder}
            onClose={() => setFolderCompileOpen(false)}
            onSelectPad={(padId) => { selectTab(padId); setFolderCompileOpen(false); requestPadFocus(padId); }}
          />
        </Suspense>
      )}

      {/* ── Pad comments (#73): floating toggle + thread panel ──
          The toggle is fixed bottom-right, so it must only show while
          the pad itself is the visible surface. Over the Assistant it
          completely covered the "Envoyer" button; the same applied to
          the graph, review, AI panel, presentation and modal dialogs. */}
      {isAuthenticated && selectedTabId && !commentsOpen && isCommentsToggleVisible({
        dashboardOpen,
        graphOpen,
        chatViewOpen,
        reviewDashboardOpen,
        flashcardStudioOpen,
        aiOpen,
        presentationMode,
        padPresentation,
        onboardingOpen,
        trashOpen,
        accountOpen,
        settingsOpen,
        commandPaletteOpen,
        quickCaptureOpen,
        unifiedAddOpen,
        themePickerOpen,
        shortcutOpen,
        libraryHealthOpen,
        docTemplateOpen,
      }) && (
        <button
          type="button"
          className="comments-toggle"
          onClick={() => setCommentsOpen(true)}
          aria-haspopup="dialog"
          aria-label={t('comments.toggle')}
        >
          <MessageSquare size={15} aria-hidden="true" />
          <span className="comments-toggle__label">{t('comments.toggle')}</span>
        </button>
      )}
      {commentsOpen && isAuthenticated && selectedTabId && (
        <Suspense fallback={null}>
          <CommentsPanel
            key={selectedTabId}
            padId={selectedTabId}
            {...(selectedTab?.title !== undefined ? { padTitle: selectedTab.title } : {})}
            onClose={() => {
              setCommentsOpen(false);
              // Échap / fermeture : rendre le focus au bouton
              // Commentaires plutôt que le perdre sur body (#33).
              requestAnimationFrame(() => {
                document.querySelector<HTMLElement>('.comments-toggle')?.focus();
              });
            }}
            highlightDraft={pendingAnchor?.padId === selectedTabId && pendingAnchor.highlight}
            pendingAnchor={
              pendingAnchor && pendingAnchor.padId === selectedTabId
                ? pendingAnchor.anchor : null
            }
            onClearPendingAnchor={() => setPendingAnchor(null)}
            focusThreadId={
              focusThread && focusThread.padId === selectedTabId
                ? focusThread.threadId : null
            }
            focusThreadNonce={focusThread?.nonce}
            orphanThreadIds={
              orphanAnchors && orphanAnchors.padId === selectedTabId
                ? orphanAnchors.threadIds : []
            }
            onLocateThread={(threadId) => {
              if (selectedTabId) {
                setLocateThread({ padId: selectedTabId, threadId, nonce: Date.now() });
              }
            }}
            onChanged={() => setCommentsVersion(v => v + 1)}
          />
        </Suspense>
      )}

      {/* ── Document template picker ── */}
      {docTemplateOpen && (
        <Suspense fallback={null}><DocumentTemplateDialog
          onBlankDrawing={() => { completeCreationFlow('drawing', 'template-dialog'); setDocTemplateOpen(false); void createBlankCanvas(); }}
          onSelect={(template) => { completeCreationFlow('document', 'template-dialog'); handleNewNoteFromTemplate(template); }}
          onSelectUser={(tpl) => { completeCreationFlow('document', 'template-dialog'); handleSelectUserTemplate(tpl); }}
          onClose={() => { abandonCreationFlow(); setDocTemplateOpen(false); }}
        /></Suspense>
      )}

      {/* ── Global overlays ── */}
      {trashOpen && isAuthenticated && (
        <Suspense fallback={null}><TrashDialog onClose={() => setTrashOpen(false)} /></Suspense>
      )}

      {accountOpen && canManageAccount && (
        <Suspense fallback={null}><AccountDialog
          excalidrawAPI={excalidrawAPI ?? undefined}
          onClose={() => setAccountOpen(false)}
        /></Suspense>
      )}

      {settingsOpen && canManageAccount && (
        <Suspense fallback={null}><SettingsDialog
          excalidrawAPI={excalidrawAPI}
          onClose={() => setSettingsOpen(false)}
        /></Suspense>
      )}

      {dashboardOpen && isAuthenticated && (
        <Dashboard
          bannerEditing={!!config && !config.demoMode}
          initialView={dashboardInitialView}
          leftOffset={sidebarWidth}
          tabs={tabs}
          isLoadingTabs={isLoadingTabs}
          workspaceFiltered={workspaceFiltered}
          onShowAllWorkspaces={() => setWorkspaceScope(null)}
          folders={folders}
          selectedTabId={selectedTabId ?? ''}
          onSelectPad={(padId, tab) => { selectTab(padId, tab); setDashboardOpen(false); requestPadFocus(padId); }}
          onUnifiedAdd={() => { beginCreationFlow('add-modal'); setUnifiedAddOpen(true); }}
          onNewCanvas={() => { recordCreation('dashboard', 'drawing'); void createBlankCanvas(); }}
          onCreateFromTemplate={(template) => { recordCreation('dashboard', 'template'); return handleCreateFromTemplate(template); }}
          onCreateDocumentTemplate={(template) => { recordCreation('dashboard', 'document'); handleNewNoteFromTemplate(template); }}
          onCreateUserTemplate={(tpl) => { recordCreation('dashboard', 'document'); handleSelectUserTemplate(tpl); }}
          onCloneStarterTemplate={(template, options) => { recordCreation('dashboard', 'template'); return handleCloneStarterTemplate(template, options); }}
          onStartReview={() => { setDashboardOpen(false); setFlashcardStudioOpen(true); }}
          onOpenFolderCompile={(folder) => { setFolderCompileFolder(folder); setFolderCompileOpen(true); setDashboardOpen(false); }}
          onClose={() => setDashboardOpen(false)}
        />
      )}

      {unifiedAddOpen && isAuthenticated && (
        <Suspense fallback={null}><UnifiedAddModal
          onClose={() => { abandonCreationFlow(); setUnifiedAddOpen(false); }}
          onIngest={() => { cancelCreationFlow(); setUnifiedAddOpen(false); setAddLinkOpen(true); }}
          onImportObsidian={() => { cancelCreationFlow(); setUnifiedAddOpen(false); setObsidianImportOpen(true); }}
          onImportRecall={() => { cancelCreationFlow(); setUnifiedAddOpen(false); setRecallImportOpen(true); }}
          onImportBookmarks={() => { cancelCreationFlow(); setUnifiedAddOpen(false); setBookmarksImportOpen(true); }}
          onImportDocx={() => { cancelCreationFlow(); setUnifiedAddOpen(false); setStructuredImportKind('docx'); }}
          onImportPdf={() => { cancelCreationFlow(); setUnifiedAddOpen(false); setStructuredImportKind('pdf'); }}
          onImportConfluence={() => { cancelCreationFlow(); setUnifiedAddOpen(false); setStructuredImportKind('confluence'); }}
          onShowBookmarklet={() => { cancelCreationFlow(); setUnifiedAddOpen(false); setBookmarkletDialogOpen(true); }}
          onQuickCapture={() => { cancelCreationFlow(); setUnifiedAddOpen(false); setQuickCaptureOpen(true); }}
          onCreateCanvas={() => { completeCreationFlow('drawing', 'add-modal'); setUnifiedAddOpen(false); setDashboardOpen(false); void createBlankCanvas(); }}
          onCreateDocument={() => { completeCreationFlow('document', 'add-modal'); setUnifiedAddOpen(false); setDashboardOpen(false); createNewDocumentAsync(); }}
          onCreateKanban={() => { completeCreationFlow('kanban', 'add-modal'); setUnifiedAddOpen(false); setDashboardOpen(false); createNewKanban(); }}
          onCreateGantt={() => { completeCreationFlow('gantt', 'add-modal'); setUnifiedAddOpen(false); setDashboardOpen(false); createNewGantt(); }}
          onCreateLatex={() => { completeCreationFlow('latex', 'add-modal'); setUnifiedAddOpen(false); setDashboardOpen(false); createNewLatex(); }}
          onCreateDatabase={() => { completeCreationFlow('database', 'add-modal'); setUnifiedAddOpen(false); setDashboardOpen(false); createNewDatabase(); }}
          onCreateDaily={() => { completeCreationFlow('daily', 'add-modal'); setUnifiedAddOpen(false); setDashboardOpen(false); createDailyNote(); }}
          onShowTemplates={() => { cancelCreationFlow(); setUnifiedAddOpen(false); setDashboardInitialView('templates'); setDashboardOpen(true); }}
        /></Suspense>
      )}

      {commandPaletteOpen && isAuthenticated && (
        <Suspense fallback={null}><CommandPalette
          tabs={tabs}
          onSelectPad={(id, tab) => { cancelCreationFlow(); selectPadAndCloseGlobalViews(id, tab); }}
          onClose={() => { abandonCreationFlow(); setCommandPaletteOpen(false); }}
          onNewCanvas={() => { completeCreationFlow('drawing', 'command-palette'); closeGlobalViews(); void createBlankCanvas(); }}
          onNewDocument={() => { completeCreationFlow('document', 'command-palette'); closeGlobalViews(); createNewDocumentAsync(); }}
          onCreatePadWithTitle={(title) => { completeCreationFlow('document', 'command-palette'); closeGlobalViews(); createDocumentWithTitleAsync(title); }}
          onCreateCanvasWithTitle={(title) => { completeCreationFlow('drawing', 'command-palette'); closeGlobalViews(); createCanvasWithTitleAsync(title); }}
          onNewKanban={() => { completeCreationFlow('kanban', 'command-palette'); closeGlobalViews(); createNewKanban(); }}
          onNewGantt={() => { completeCreationFlow('gantt', 'command-palette'); closeGlobalViews(); createNewGantt(); }}
          onNewDatabase={() => { completeCreationFlow('database', 'command-palette'); closeGlobalViews(); createNewDatabase(); }}
          onDailyNote={() => { completeCreationFlow('daily', 'command-palette'); closeGlobalViews(); createDailyNote(); }}
          onGraph={() => { cancelCreationFlow(); closeGlobalViews(); setGraphOpen(true); }}
          onDashboard={() => { cancelCreationFlow(); closeGlobalViews(); setDashboardOpen(true); }}
          {...(canManageAccount ? {
            onAccount: () => { cancelCreationFlow(); setAccountOpen(true); },
            onSettings: () => { cancelCreationFlow(); setSettingsOpen(true); },
            onExportZip: () => { cancelCreationFlow(); exportAllZip(); },
          } : {})}
          onToggleGrid={() => { cancelCreationFlow(); handleToggleGrid(); }}
          onQuickCapture={() => { cancelCreationFlow(); setCommandPaletteOpen(false); setQuickCaptureOpen(true); }}
          onImportObsidian={() => { cancelCreationFlow(); setCommandPaletteOpen(false); setObsidianImportOpen(true); }}
          onAddFromLink={() => { cancelCreationFlow(); setCommandPaletteOpen(false); setAddLinkOpen(true); }}
          onSmartResearch={() => { cancelCreationFlow(); setCommandPaletteOpen(false); setSmartResearchOpen(true); }}
          onFlashcardStudio={() => { cancelCreationFlow(); setCommandPaletteOpen(false); setFlashcardStudioOpen(true); }}
          onOpenGuide={() => { cancelCreationFlow(); setCommandPaletteOpen(false); seedWelcomeGuide({ open: true }); }}
          onShortcuts={() => { cancelCreationFlow(); setShortcutOpen(true); }}
        /></Suspense>
      )}

      {/* ── Onboarding (first launch; only after confirmed sign-in,
          never before/behind the login dialog, and never in the
          read-only public demo where creating pads and configuring
          local AI are both off) ── */}
      {shouldMountOnboarding({ onboardingOpen, isAuthenticated, isLoadingAuth, isAuthStatusError, config, configError }) && (
        <Suspense fallback={null}><Onboarding
          onDone={() => setOnboardingOpen(false)}
          onCreatePad={(type) => {
            if (type === 'canvas') void createBlankCanvas();
            else if (type === 'document') createNewDocumentAsync();
            else if (type === 'kanban') createNewKanban();
            else if (type === 'gantt') createNewGantt();
          }}
          onSeedWelcome={seedWelcomeGuide}
        /></Suspense>
      )}

      {/* ── Theme picker ── */}
      {themePickerOpen && (
        <Suspense fallback={null}><ThemePicker
          currentThemeId={currentThemeId}
          onSelect={(theme: Theme) => { setCurrentThemeId(theme.id); setThemePickerOpen(false); }}
          onClose={() => setThemePickerOpen(false)}
          onOpenBuilder={() => { setThemePickerOpen(false); setThemeBuilderOpen(true); }}
        /></Suspense>
      )}

      {/* ── Theme builder (custom presets) ── */}
      {themeBuilderOpen && (
        <Suspense fallback={null}><ThemeBuilder
          initialThemeId={currentThemeId}
          onClose={() => setThemeBuilderOpen(false)}
          onApply={(theme: Theme) => setCurrentThemeId(theme.id)}
          onSaved={(theme: Theme) => { setCurrentThemeId(theme.id); setThemeBuilderOpen(false); }}
        /></Suspense>
      )}

      {/* ── Shortcut overlay ── */}
      {shortcutOpen && (
        <Suspense fallback={null}><ShortcutOverlay onClose={() => setShortcutOpen(false)} /></Suspense>
      )}

      {/* ── Flashcard Studio ── */}
      {flashcardStudioOpen && (
        <Suspense fallback={null}><FlashcardStudio
          tabs={tabs}
          onClose={() => setFlashcardStudioOpen(false)}
          onSelectPad={selectPadAndCloseGlobalViews}
        /></Suspense>
      )}

      {/* ── Review Dashboard (chantier #20) ── */}
      {reviewDashboardOpen && (
        <Suspense fallback={null}><ReviewDashboard
          onClose={() => setReviewDashboardOpen(false)}
          onStartReview={() => { setReviewDashboardOpen(false); setFlashcardStudioOpen(true); }}
        /></Suspense>
      )}

      {/* ── Library health: duplicates & clusters (#122) ── */}
      {libraryHealthOpen && (
        <Suspense fallback={null}><LibraryHealth
          onClose={() => setLibraryHealthOpen(false)}
          onSelectPad={selectPadAndCloseGlobalViews}
        /></Suspense>
      )}

      {/* ── Tag control: counts, favorites, merge/move, rules (#491) ── */}
      {tagControlOpen && (
        <Suspense fallback={null}><TagControl
          onClose={() => setTagControlOpen(false)}
        /></Suspense>
      )}

      {/* ── Per-folder concept graph: opt-in, passages, hide (#498) ── */}
      {folderConceptsFolder !== null && (
        <Suspense fallback={null}><FolderConceptPanel
          folder={folderConceptsFolder}
          onClose={() => setFolderConceptsFolder(null)}
          onSelectPad={(id) => { setFolderConceptsFolder(null); selectPadAndCloseGlobalViews(id); }}
        /></Suspense>
      )}

      {/* ── Capture inbox: triage agent proposals, grouped validation (#501) ── */}
      {captureInboxOpen && (
        <Suspense fallback={null}><CaptureInbox
          onClose={() => setCaptureInboxOpen(false)}
        /></Suspense>
      )}

      {/* ── Quick capture modal ── */}
      {quickCaptureOpen && (
        <Suspense fallback={null}><QuickCapture
          scratchPadId={tabs.find(t => t.isScratch)?.id ?? null}
          onClose={() => setQuickCaptureOpen(false)}
          onScratchEnsured={() => { void refetchTabs(); }}
        /></Suspense>
      )}

      {/* ── Obsidian import dialog ── */}
      {obsidianImportOpen && (
        <Suspense fallback={null}><ObsidianImport
          onClose={() => setObsidianImportOpen(false)}
          onImported={(ids) => {
            refetchTabs();
            const firstId = ids[0];
            if (firstId) selectTab(firstId);
          }}
        /></Suspense>
      )}

      {/* ── Recall import dialog ── */}
      {recallImportOpen && (
        <Suspense fallback={null}><RecallImport
          onClose={() => setRecallImportOpen(false)}
          onImported={(ids) => {
            refetchTabs();
            const firstId = ids[0];
            if (firstId) selectTab(firstId);
          }}
        /></Suspense>
      )}

      {/* ── Bookmarks import dialog (chantier #11) ── */}
      {bookmarksImportOpen && (
        <Suspense fallback={null}><BookmarksImport
          onClose={() => setBookmarksImportOpen(false)}
          onImported={(ids) => {
            refetchTabs();
            const firstId = ids[0];
            if (firstId) selectTab(firstId);
          }}
        /></Suspense>
      )}

      {/* ── DOCX / PDF / Confluence structured import (#468) ── */}
      {structuredImportKind && (
        <Suspense fallback={null}><StructuredImport
          kind={structuredImportKind}
          onClose={() => setStructuredImportKind(undefined)}
          onImported={(ids) => {
            refetchTabs();
            const firstId = ids[0];
            if (firstId) selectTab(firstId);
          }}
        /></Suspense>
      )}

      {/* ── Bookmarklet dialog (chantier #12) ── */}
      {bookmarkletDialogOpen && (
        <Suspense fallback={null}><BookmarkletDialog onClose={() => setBookmarkletDialogOpen(false)} /></Suspense>
      )}

      {/* ── Add from link (web / PDF / YouTube ingestion) ── */}
      {addLinkOpen && (
        <Suspense fallback={null}><AddFromLink
          tabs={tabs}
          {...(bookmarkletUrl ? { initialUrl: bookmarkletUrl } : {})}
          onClose={() => { setAddLinkOpen(false); setBookmarkletUrl(null); }}
          onCreated={(id) => { refetchTabs(); selectTab(id); }}
        /></Suspense>
      )}

      {/* ── Smart Research (web search → cited note) ── */}
      {smartResearchOpen && (
        <Suspense fallback={null}><SmartResearch
          onClose={() => setSmartResearchOpen(false)}
          onCreated={(id) => { refetchTabs(); selectTab(id); }}
        /></Suspense>
      )}

      {graphOpen && isAuthenticated && (
        <Suspense fallback={null}><GraphView
          onClose={() => setGraphOpen(false)}
          onSelectPad={(id) => { selectTab(id); setGraphOpen(false); }}
        /></Suspense>
      )}

      {chatViewOpen && isAuthenticated && (
        <Suspense fallback={<PadLoading />}>
          <ChatView onClose={() => setChatViewOpen(false)} />
        </Suspense>
      )}

      {isOffline && <OfflineBanner raised={!!config?.demoMode} />}
    </>
  );
}

// Builds presentation slides inside the lazy PadPresentation chunk so the
// markdown/kanban slide builders stay out of the main bundle (issue #71).
function PadPresentationWithSlides({ title, isKanban, documentContent, kanbanData, onClose }: {
  title: string;
  isKanban: boolean;
  documentContent: string;
  kanbanData: KanbanData | null;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [slides, setSlides] = useState<import('./ui/PadPresentation').PresentationSlide[] | null>(null);
  useEffect(() => {
    let cancelled = false;
    void import('./ui/PadPresentation').then(mod => {
      if (cancelled) return;
      setSlides(isKanban && kanbanData
        ? mod.buildKanbanSlides(kanbanData, {
            overview: t('presentation.overview'),
            cardsCount: count => t('presentation.cardsCount', { count }),
            untitledColumn: t('kanban.untitled'),
            untitledCard: t('kanban.untitled'),
          })
        : mod.buildDocumentSlides(documentContent, i => t('presentation.slide', { number: i + 1 })));
    });
    return () => { cancelled = true; };
  }, [isKanban, kanbanData, documentContent, t]);
  if (!slides) return null;
  return <PadPresentation title={title} slides={slides} onClose={onClose} />;
}
