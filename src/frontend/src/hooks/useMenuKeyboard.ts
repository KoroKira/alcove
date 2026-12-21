import { useEffect, useRef, type RefObject } from 'react';

const ITEMS =
  'button:not([disabled]), a[href], [role="menuitem"]:not([aria-disabled="true"]):not([disabled]), [role="menuitemradio"]:not([aria-disabled="true"]):not([disabled])';

/**
 * Menu keyboard contract for hand-rolled menus/popovers that do not use
 * the Menu primitive (pad context menu, sidebar tools/folder menus,
 * kanban move/template menus, split-doc picker): focus moves to the
 * first item on open, ArrowUp/ArrowDown/Home/End walk the items,
 * Escape closes this menu alone (capture + stopPropagation, like
 * Dialog/useModalKeyboard: a bubble listener let the view behind --
 * dashboard, focus mode -- react to the same Escape), Tab closes the
 * menu and continues from the opener, and Escape/Tab restore focus to
 * the element that opened the menu instead of dropping it on <body>.
 *
 * When the menu closes while focus is still inside it (selection,
 * outside click), focus returns to the opener; an action that moves
 * focus itself (rename input, dialog, new pad...) wins, because its
 * focus target is outside the menu or takes focus after unmount.
 */
export function useMenuKeyboard(
  containerRef: RefObject<HTMLElement | null>,
  open: boolean,
  onClose: () => void,
) {
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) return;
    const previouslyFocused = document.activeElement;
    const node = containerRef.current;
    if (!node) return;
    const items = () => Array.from(node.querySelectorAll<HTMLElement>(ITEMS));
    items()[0]?.focus();

    const restore = () => {
      if (previouslyFocused instanceof HTMLElement && previouslyFocused.isConnected) {
        previouslyFocused.focus();
      }
    };
    const handler = (e: KeyboardEvent) => {
      const target = e.target;
      if (!(target instanceof Node) || !node.contains(target)) return;
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        onCloseRef.current();
        restore();
        return;
      }
      if (e.key === 'Tab') {
        // Close and let the default Tab continue from the opener.
        onCloseRef.current();
        restore();
        return;
      }
      if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'Home' && e.key !== 'End') return;
      const list = items();
      if (list.length === 0) return;
      e.preventDefault();
      e.stopPropagation();
      const current = list.indexOf(document.activeElement as HTMLElement);
      const next =
        e.key === 'Home' ? 0
        : e.key === 'End' ? list.length - 1
        : e.key === 'ArrowDown' ? (current + 1) % list.length
        : (current - 1 + list.length) % list.length;
      list[next]?.focus();
    };
    document.addEventListener('keydown', handler, true);
    return () => {
      document.removeEventListener('keydown', handler, true);
      if (node.contains(document.activeElement)) restore();
    };
    // containerRef is stable; onClose is read through a ref.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
}
