/**
 * Single source of truth for Alcove keyboard shortcuts.
 *
 * Consumed by:
 *  - hooks/useKeyboardShortcuts.ts (global bindings, `handler` set)
 *  - ui/ShortcutOverlay.tsx        (in-app reference, Cmd+/)
 *  - scripts/generate-shortcuts-doc.mjs (docs/SHORTCUTS.md)
 *
 * Add a shortcut here and it shows up everywhere. Descriptions live in
 * i18n under `shortcuts.*` so the overlay follows the UI language.
 * Kanban entries + platform-aware modifier display: contributed by
 * Bernardo Araújo Iannini (@iannini25), GitHub PR #140.
 */

export type ShortcutHandlerName =
  | 'onNewPad' | 'onSearch' | 'onToggleGrid' | 'onDashboard'
  | 'onCommandPalette' | 'onDailyNote' | 'onGraph' | 'onToggleSidebar'
  | 'onFocusMode' | 'onQuickCapture' | 'onShortcuts' | 'onHome' | 'onWorkspaceSwitcher'
  | 'onUnifiedAdd' | 'onChat' | 'onNewDrawing';

export type ShortcutGroupId = 'navigation' | 'create' | 'interface' | 'presentation' | 'kanban';

export interface ShortcutDef {
  id: string;
  group: ShortcutGroupId;
  /** Display keys, e.g. ['⌘', '⇧', 'N']. */
  keys: string[];
  /** i18n key under `shortcuts.*`. */
  descKey: string;
  /** Global binding handled by useKeyboardShortcuts. Omit for contextual
   *  shortcuts (presentation mode, dialogs) documented for reference. */
  handler?: ShortcutHandlerName;
  /** Exact `KeyboardEvent.key` value for global bindings. */
  key?: string;
  /** Required Shift state when set; undefined = don't care. */
  shift?: boolean;
  /** Ignore the binding while typing in an input/textarea/contentEditable. */
  skipWhenTyping?: boolean;
}

export const SHORTCUT_GROUPS: ShortcutGroupId[] = ['navigation', 'create', 'interface', 'presentation', 'kanban'];

export const SHORTCUTS: ShortcutDef[] = [
  // Navigation
  { id: 'command-palette', group: 'navigation', keys: ['⌘', 'K'], descKey: 'shortcuts.commandPalette', handler: 'onSearch', key: 'k' },
  { id: 'command-palette-alias', group: 'navigation', keys: ['⌘', 'P'], descKey: 'shortcuts.commandPaletteAlias', handler: 'onCommandPalette', key: 'p' },
  { id: 'dashboard', group: 'navigation', keys: ['⌘', 'D'], descKey: 'shortcuts.dashboard', handler: 'onDashboard', key: 'd' },
  { id: 'home', group: 'navigation', keys: ['⌘', '⇧', 'H'], descKey: 'shortcuts.home', handler: 'onHome', key: 'H', shift: true },
  { id: 'graph', group: 'navigation', keys: ['⌘', '⇧', 'G'], descKey: 'shortcuts.graph', handler: 'onGraph', key: 'G', shift: true },
  { id: 'chat', group: 'navigation', keys: ['⌘', '⇧', 'O'], descKey: 'shortcuts.chat', handler: 'onChat', key: 'O', shift: true },
  { id: 'sidebar', group: 'navigation', keys: ['⌘', '\\'], descKey: 'shortcuts.sidebar', handler: 'onToggleSidebar', key: '\\' },
  { id: 'help', group: 'navigation', keys: ['⌘', '/'], descKey: 'shortcuts.help', handler: 'onShortcuts', key: '/' },
  { id: 'workspace-switcher', group: 'navigation', keys: ['⌘', '⇧', 'W'], descKey: 'shortcuts.workspaceSwitcher', handler: 'onWorkspaceSwitcher', key: 'W', shift: true },
  // Create
  { id: 'new-pad', group: 'create', keys: ['⌘', 'N'], descKey: 'shortcuts.newPad', handler: 'onNewPad', key: 'n', shift: false, skipWhenTyping: true },
  { id: 'new-drawing', group: 'create', keys: ['⌘', '⇧', 'D'], descKey: 'shortcuts.newDrawing', handler: 'onNewDrawing', key: 'D', shift: true },
  { id: 'unified-add', group: 'create', keys: ['⌘', '⇧', 'A'], descKey: 'shortcuts.unifiedAdd', handler: 'onUnifiedAdd', key: 'A', shift: true },
  { id: 'quick-capture', group: 'create', keys: ['⌘', '⇧', 'N'], descKey: 'shortcuts.quickCapture', handler: 'onQuickCapture', key: 'N', shift: true },
  { id: 'quick-capture-save', group: 'create', keys: ['⌘', 'Enter'], descKey: 'shortcuts.quickCaptureSave' },
  { id: 'daily-note', group: 'create', keys: ['⌘', 'T'], descKey: 'shortcuts.dailyNote', handler: 'onDailyNote', key: 't' },
  // Interface
  { id: 'focus-mode', group: 'interface', keys: ['⌘', '⇧', 'F'], descKey: 'shortcuts.focusMode', handler: 'onFocusMode', key: 'F', shift: true },
  { id: 'grid', group: 'interface', keys: ['⌘', 'G'], descKey: 'shortcuts.grid', handler: 'onToggleGrid', key: 'g' },
  { id: 'escape', group: 'interface', keys: ['Esc'], descKey: 'shortcuts.escape' },
  // Flashcards review session (contextual, handled in ui/FlashcardStudio.tsx)
  { id: 'flashcard-flip', group: 'interface', keys: ['Space', 'Enter'], descKey: 'shortcuts.flashcardFlip' },
  { id: 'flashcard-grade', group: 'interface', keys: ['1', '2', '3', '4'], descKey: 'shortcuts.flashcardGrade' },
  // Database grid (contextual, handled in pad/DatabasePad.tsx)
  { id: 'database-nav', group: 'interface', keys: ['↑', '↓', '←', '→', 'Enter'], descKey: 'shortcuts.databaseNav' },
  { id: 'database-escape', group: 'interface', keys: ['Esc'], descKey: 'shortcuts.databaseEscape' },
  // Notifications panel (contextual, handled in ui/NotificationCenter.tsx)
  { id: 'notifications-nav', group: 'interface', keys: ['↑', '↓', 'Home', 'End'], descKey: 'shortcuts.notificationsNav' },
  // Comments panel (contextual, handled in ui/CommentsPanel.tsx)
  { id: 'comments-nav', group: 'interface', keys: ['↑', '↓', 'Home', 'End'], descKey: 'shortcuts.commentsNav' },
  // Trash dialog (contextual, handled in ui/TrashDialog.tsx)
  { id: 'trash-nav', group: 'interface', keys: ['↑', '↓', 'Home', 'End'], descKey: 'shortcuts.trashNav' },
  // Share dialog (contextual, handled in ui/ShareDialog.tsx)
  { id: 'share-nav', group: 'interface', keys: ['↑', '↓', 'Home', 'End'], descKey: 'shortcuts.shareNav' },
  // API tokens settings (contextual, handled in ui/ApiTokens.tsx)
  { id: 'api-tokens-nav', group: 'interface', keys: ['↑', '↓', 'Home', 'End'], descKey: 'shortcuts.apiTokensNav' },
  // Webhooks account section (contextual, handled in ui/Webhooks.tsx)
  { id: 'webhooks-nav', group: 'interface', keys: ['↑', '↓', 'Home', 'End'], descKey: 'shortcuts.webhooksNav' },
  // Agent approvals settings (contextual, handled in ui/AgentApprovals.tsx)
  { id: 'agent-approvals-nav', group: 'interface', keys: ['↑', '↓', 'Home', 'End'], descKey: 'shortcuts.agentApprovalsNav' },
  // Agent journal settings (contextual, handled in ui/AgentJournal.tsx)
  { id: 'agent-journal-nav', group: 'interface', keys: ['↑', '↓', 'Home', 'End'], descKey: 'shortcuts.agentJournalNav' },
  // Invitations admin settings (contextual, handled in ui/InvitationsAdmin.tsx)
  { id: 'invitations-nav', group: 'interface', keys: ['↑', '↓', 'Home', 'End'], descKey: 'shortcuts.invitationsNav' },
  // Theme picker grid (contextual, handled in ui/ThemePicker.tsx)
  { id: 'themes-nav', group: 'interface', keys: ['←', '→', '↑', '↓', 'Home', 'End'], descKey: 'shortcuts.themesNav' },
  { id: 'models-nav', group: 'interface', keys: ['↑', '↓', 'Home', 'End'], descKey: 'shortcuts.modelsNav' },
  // Dashboard / full-page search card grid (contextual, handled in ui/Dashboard.tsx)
  { id: 'dashboard-nav', group: 'interface', keys: ['←', '→', '↑', '↓', 'Home', 'End'], descKey: 'shortcuts.dashboardNav' },
  // Workspace settings members list (contextual, handled in ui/WorkspaceSettingsDialog.tsx)
  { id: 'workspace-members-nav', group: 'interface', keys: ['↑', '↓', 'Home', 'End'], descKey: 'shortcuts.workspaceMembersNav' },
  // Document backlinks (contextual, handled in pad/DocumentPad.tsx)
  { id: 'backlinks-nav', group: 'interface', keys: ['←', '→', '↑', '↓', 'Home', 'End'], descKey: 'shortcuts.backlinksNav' },
  // Contextual (Monaco): Ctrl+M, Ctrl+Shift+M on macOS.
  { id: 'editor-tab-focus', group: 'interface', keys: ['Ctrl', 'M'], descKey: 'shortcuts.editorTabFocus' },
  // Presentation (canvas frames, document slides, kanban columns)
  { id: 'presentation-next', group: 'presentation', keys: ['Space', '→', '↓'], descKey: 'shortcuts.presentationNext' },
  { id: 'presentation-prev', group: 'presentation', keys: ['←', '↑'], descKey: 'shortcuts.presentationPrev' },
  { id: 'presentation-exit', group: 'presentation', keys: ['Esc'], descKey: 'shortcuts.presentationExit' },
  { id: 'presentation-notes', group: 'presentation', keys: ['N'], descKey: 'shortcuts.presentationNotes' },
  // Kanban card editor (contextual, handled in pad/KanbanPad.tsx)
  { id: 'kanban-save-close', group: 'kanban', keys: ['Esc'], descKey: 'shortcuts.kanbanSaveClose' },
  { id: 'kanban-next-field', group: 'kanban', keys: ['Tab'], descKey: 'shortcuts.kanbanNextField' },
  { id: 'kanban-prev-field', group: 'kanban', keys: ['⇧', 'Tab'], descKey: 'shortcuts.kanbanPrevField' },
];

export const GLOBAL_SHORTCUTS = SHORTCUTS.filter(
  (s): s is ShortcutDef & { handler: ShortcutHandlerName; key: string } =>
    Boolean(s.handler && s.key),
);

/** True on macOS/iOS, where the modifier key is Cmd (⌘); Ctrl elsewhere. */
export const isApplePlatform = (platform: string): boolean =>
  /^(Mac|iPhone|iPad)/.test(platform);

/** Display form of a registry key for the current platform: the registry
 *  stores '⌘' for the modifier, shown as Ctrl on Windows/Linux. */
export const displayShortcutKey = (key: string, platform: string): string =>
  key === '⌘' && !isApplePlatform(platform) ? 'Ctrl' : key;
