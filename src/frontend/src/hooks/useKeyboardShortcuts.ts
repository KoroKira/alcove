import { useEffect } from 'react';
import { GLOBAL_SHORTCUTS, type ShortcutHandlerName } from '../constants/shortcuts';

export type ShortcutHandlers = Partial<Record<ShortcutHandlerName, () => void>>;

const isTyping = () => {
  const el = document.activeElement;
  if (!el) return false;
  const tag = el.tagName.toLowerCase();
  return tag === 'input' || tag === 'textarea' || (el as HTMLElement).isContentEditable;
};

/**
 * Global keyboard shortcuts, driven by the registry in
 * constants/shortcuts.ts (also rendered by ShortcutOverlay and
 * docs/SHORTCUTS.md). Cmd on macOS, Ctrl elsewhere.
 *
 * The command palette (⌘K/⌘P) and the shortcut help (⌘/) are bound in
 * the capture phase: Monaco swallows Ctrl+K as its chord prefix and
 * toggles a comment on Ctrl+/, so a bubble-phase listener never saw
 * ⌘K from inside the editor and ⌘/ both commented the line and opened
 * the help. Those three keys belong to Alcove everywhere, editor
 * included — that is also the keyboard user's way out of the editor.
 * Every other shortcut stays bubble-phase so editor bindings such as
 * Ctrl+D (multi-cursor) keep working while typing.
 */
const CAPTURE_HANDLERS: ReadonlySet<ShortcutHandlerName> = new Set([
  'onSearch', 'onCommandPalette', 'onShortcuts',
]);

export const useKeyboardShortcuts = (handlers: ShortcutHandlers) => {
  useEffect(() => {
    const handleKeyDown = (capture: boolean) => (e: KeyboardEvent) => {
      if (!e.metaKey && !e.ctrlKey) return;
      for (const def of GLOBAL_SHORTCUTS) {
        if (CAPTURE_HANDLERS.has(def.handler) !== capture) continue;
        if (e.key !== def.key) continue;
        if (def.shift !== undefined && e.shiftKey !== def.shift) continue;
        if (def.skipWhenTyping && isTyping()) return;
        e.preventDefault();
        if (capture) e.stopPropagation();
        handlers[def.handler]?.();
        return;
      }
    };
    const onCapture = handleKeyDown(true);
    const onBubble = handleKeyDown(false);
    document.addEventListener('keydown', onCapture, true);
    document.addEventListener('keydown', onBubble);
    return () => {
      document.removeEventListener('keydown', onCapture, true);
      document.removeEventListener('keydown', onBubble);
    };
  }, [handlers]);
};
