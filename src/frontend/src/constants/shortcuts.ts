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
 */

export type ShortcutHandlerName =
  | 'onNewPad' | 'onSearch' | 'onToggleGrid' | 'onDashboard'
  | 'onCommandPalette' | 'onDailyNote' | 'onGraph' | 'onToggleSidebar'
  | 'onFocusMode' | 'onQuickCapture' | 'onShortcuts' | 'onHome'
  | 'onUnifiedAdd' | 'onChat';

export type ShortcutGroupId = 'navigation' | 'create' | 'interface' | 'presentation';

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

export const SHORTCUT_GROUPS: ShortcutGroupId[] = ['navigation', 'create', 'interface', 'presentation'];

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
  // Create
  { id: 'new-pad', group: 'create', keys: ['⌘', 'N'], descKey: 'shortcuts.newPad', handler: 'onNewPad', key: 'n', shift: false, skipWhenTyping: true },
  { id: 'unified-add', group: 'create', keys: ['⌘', '⇧', 'A'], descKey: 'shortcuts.unifiedAdd', handler: 'onUnifiedAdd', key: 'A', shift: true },
  { id: 'quick-capture', group: 'create', keys: ['⌘', '⇧', 'N'], descKey: 'shortcuts.quickCapture', handler: 'onQuickCapture', key: 'N', shift: true },
  { id: 'quick-capture-save', group: 'create', keys: ['⌘', 'Enter'], descKey: 'shortcuts.quickCaptureSave' },
  { id: 'daily-note', group: 'create', keys: ['⌘', 'T'], descKey: 'shortcuts.dailyNote', handler: 'onDailyNote', key: 't' },
  // Interface
  { id: 'focus-mode', group: 'interface', keys: ['⌘', '⇧', 'F'], descKey: 'shortcuts.focusMode', handler: 'onFocusMode', key: 'F', shift: true },
  { id: 'grid', group: 'interface', keys: ['⌘', 'G'], descKey: 'shortcuts.grid', handler: 'onToggleGrid', key: 'g' },
  { id: 'escape', group: 'interface', keys: ['Esc'], descKey: 'shortcuts.escape' },
  // Presentation (canvas)
  { id: 'presentation-next', group: 'presentation', keys: ['Space', '→', '↓'], descKey: 'shortcuts.presentationNext' },
  { id: 'presentation-prev', group: 'presentation', keys: ['←', '↑'], descKey: 'shortcuts.presentationPrev' },
  { id: 'presentation-exit', group: 'presentation', keys: ['Esc'], descKey: 'shortcuts.presentationExit' },
];

export const GLOBAL_SHORTCUTS = SHORTCUTS.filter(
  (s): s is ShortcutDef & { handler: ShortcutHandlerName; key: string } =>
    Boolean(s.handler && s.key),
);
