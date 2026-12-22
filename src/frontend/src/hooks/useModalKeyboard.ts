import { useEffect, useRef, type RefObject } from 'react';

// tabindex="-1" elements (roving-tabindex cards/rows) are focusable
// by script/arrows but NOT in the Tab order: counting them as trap
// ends let Tab escape the modal to <body> (ThemePicker grid, #33).
const FOCUSABLE =
  'a[href]:not([tabindex="-1"]), button:not([disabled]):not([tabindex="-1"]), input:not([disabled]):not([tabindex="-1"]), select:not([disabled]):not([tabindex="-1"]), textarea:not([disabled]):not([tabindex="-1"]), [tabindex]:not([tabindex="-1"])';

/**
 * Modal keyboard contract for hand-rolled aria-modal surfaces that do
 * not use the Dialog primitive (UnifiedAddModal, QuickCapture,
 * ThemePicker, QuizModal): focus moves in on open, Tab cycles inside,
 * Escape closes this surface alone, focus is restored to the opener.
 *
 * Capture phase + stopPropagation, like Dialog: a bubble-phase
 * listener let the view behind (dashboard, focus mode) react to the
 * same Escape, so one keypress closed two layers. onClose is kept in
 * a ref and the effect mounts once: with [onClose] as a dependency, a
 * parent re-render mid-dispatch removed the listener before its turn
 * and the surface stayed open (the #365 template-dialog bug).
 */
export function useModalKeyboard(
  containerRef: RefObject<HTMLElement | null>,
  onClose: () => void,
  initialFocusRef?: RefObject<HTMLElement | null>,
) {
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const initialFocus = useRef(initialFocusRef);
  initialFocus.current = initialFocusRef;

  useEffect(() => {
    const previouslyFocused = document.activeElement;
    const node = containerRef.current;
    const first = node?.querySelector<HTMLElement>(FOCUSABLE);
    (initialFocus.current?.current ?? first ?? node)?.focus();

    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        // An open Select listbox or Menu panel inside is the topmost
        // surface: Escape closes it alone, the modal stays open
        // (Dialog rule).
        const target = e.target;
        if (target instanceof Element && target.closest('.ap-select__listbox, .ap-menu__panel')) return;
        e.preventDefault();
        e.stopPropagation();
        onCloseRef.current();
        return;
      }
      if (e.key !== 'Tab' || !node) return;
      const focusable = Array.from(node.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (focusable.length === 0) { e.preventDefault(); return; }
      const firstEl = focusable[0];
      const lastEl = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (e.shiftKey && (active === firstEl || !node.contains(active))) {
        e.preventDefault();
        lastEl?.focus();
      } else if (!e.shiftKey && (active === lastEl || !node.contains(active))) {
        e.preventDefault();
        firstEl?.focus();
      }
    };
    document.addEventListener('keydown', handler, true);
    return () => {
      document.removeEventListener('keydown', handler, true);
      if (previouslyFocused instanceof HTMLElement && previouslyFocused.isConnected) {
        previouslyFocused.focus();
      }
    };
    // Mount-once by design (see above); containerRef is stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
}
