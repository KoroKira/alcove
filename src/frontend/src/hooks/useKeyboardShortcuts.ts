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
 */
export const useKeyboardShortcuts = (handlers: ShortcutHandlers) => {
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (!e.metaKey && !e.ctrlKey) return;
      for (const def of GLOBAL_SHORTCUTS) {
        if (e.key !== def.key) continue;
        if (def.shift !== undefined && e.shiftKey !== def.shift) continue;
        if (def.skipWhenTyping && isTyping()) return;
        e.preventDefault();
        handlers[def.handler]?.();
        return;
      }
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [handlers]);
};
