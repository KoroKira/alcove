/**
 * Virtual-keyboard awareness (issue #117).
 *
 * On iOS Safari the layout viewport does not shrink when the virtual
 * keyboard opens: `100dvh` still spans the full screen, so bottom-anchored
 * composers and the command palette render *behind* the keyboard (measured
 * 390x844 with a 344px keyboard: chat composer at 721-787px, palette
 * bottom 271px under the keyboard top). Only `window.visualViewport`
 * reports the visible slice.
 *
 * This module publishes that slice as CSS custom properties on <html>:
 *   --ap-vv-height   visible height in px (falls back to 100dvh in CSS)
 *   --ap-kb-inset    keyboard height in px, 0 when no keyboard is open
 * and toggles `.ap-keyboard-open` on <html> so _responsive.scss can lift
 * composers above the keyboard, shrink the palette/dialogs to the visible
 * slice and hide the bottom nav the keyboard covers anyway.
 *
 * The keyboard inset is only trusted above a threshold: mobile browser
 * chrome (URL bar collapsing) also shrinks the visual viewport by a few
 * dozen px, and treating that as a keyboard would make layouts jump
 * while scrolling.
 */

export const KEYBOARD_MIN_INSET_PX = 80;

/** Keyboard height implied by a visual-viewport reading, 0 when closed. */
export function keyboardInset(
  layoutHeight: number,
  visualHeight: number,
  visualOffsetTop: number,
): number {
  const inset = Math.round(layoutHeight - visualHeight - visualOffsetTop);
  return inset >= KEYBOARD_MIN_INSET_PX ? inset : 0;
}

/**
 * Monaco font size for the current viewport. Monaco's internal textarea
 * is excluded from the global 16px anti-iOS-zoom rule (its cursor math
 * assumes the configured size), so on phones the editor itself must run
 * at >= 16px or iOS zooms the whole page when editing starts. Desktop
 * keeps its denser size.
 */
export function editorFontSize(desktopPx: number, viewportWidth: number): number {
  return viewportWidth <= 768 ? Math.max(16, desktopPx) : desktopPx;
}

interface VisualViewportLike {
  height: number;
  offsetTop: number;
  addEventListener(type: string, listener: () => void): void;
  removeEventListener(type: string, listener: () => void): void;
}

interface WindowLike {
  innerHeight: number;
  visualViewport?: VisualViewportLike | null;
  addEventListener(type: string, listener: () => void): void;
  removeEventListener(type: string, listener: () => void): void;
  document: { documentElement: HTMLElement };
}

/**
 * Start publishing --ap-vv-height / --ap-kb-inset / .ap-keyboard-open.
 * No-op (returns a no-op cleanup) where visualViewport is unavailable:
 * CSS fallbacks (100dvh) keep the previous behaviour there.
 */
export function installVisualViewportVars(win: WindowLike = window): () => void {
  const vv = win.visualViewport;
  if (!vv) return () => {};
  const root = win.document.documentElement;

  const update = () => {
    const inset = keyboardInset(win.innerHeight, vv.height, vv.offsetTop);
    root.style.setProperty('--ap-vv-height', `${Math.round(vv.height)}px`);
    root.style.setProperty('--ap-kb-inset', `${inset}px`);
    root.classList.toggle('ap-keyboard-open', inset > 0);
  };

  update();
  vv.addEventListener('resize', update);
  vv.addEventListener('scroll', update);
  win.addEventListener('orientationchange', update);
  return () => {
    vv.removeEventListener('resize', update);
    vv.removeEventListener('scroll', update);
    win.removeEventListener('orientationchange', update);
    root.style.removeProperty('--ap-vv-height');
    root.style.removeProperty('--ap-kb-inset');
    root.classList.remove('ap-keyboard-open');
  };
}
