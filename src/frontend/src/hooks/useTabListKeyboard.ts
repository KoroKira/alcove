import type { KeyboardEvent } from 'react';

/**
 * ARIA tabs keyboard contract for the hand-rolled tablists (dashboard
 * search mode Texte/IA, template gallery filters): they declared
 * role="tablist"/role="tab" but every tab stayed a Tab stop and the
 * arrow keys did nothing, so a screen reader announced a tablist
 * whose documented gestures were dead (issue #33 audit 2026-12-21).
 *
 * Attach as onKeyDown on the tablist container and give the selected
 * tab tabIndex 0, the others -1 (roving tabindex). ArrowLeft/
 * ArrowRight walk the tabs (wrapping), Home/End jump to the ends,
 * and activation follows focus (automatic activation: both tablists
 * switch instantly, like a click).
 */
export function tabListKeyDown(e: KeyboardEvent<HTMLElement>) {
  if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight' && e.key !== 'Home' && e.key !== 'End') return;
  const tabs = Array.from(
    e.currentTarget.querySelectorAll<HTMLElement>('[role="tab"]:not([disabled])'),
  );
  if (tabs.length === 0) return;
  const current = tabs.indexOf(document.activeElement as HTMLElement);
  if (current === -1) return;
  e.preventDefault();
  const next =
    e.key === 'Home' ? 0
    : e.key === 'End' ? tabs.length - 1
    : e.key === 'ArrowRight' ? (current + 1) % tabs.length
    : (current - 1 + tabs.length) % tabs.length;
  tabs[next]?.focus();
  tabs[next]?.click();
}
