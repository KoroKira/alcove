import { describe, expect, it } from 'vitest';
import {
  editorFontSize,
  installVisualViewportVars,
  keyboardInset,
} from './visualViewport';

describe('keyboardInset (#117)', () => {
  it('reports the keyboard height on a phone with the keyboard open', () => {
    // iPhone-class layout viewport 844, visible slice 500 under a
    // 344px keyboard.
    expect(keyboardInset(844, 500, 0)).toBe(344);
    expect(keyboardInset(740, 396, 0)).toBe(344);
  });

  it('ignores browser-chrome shrink and closed keyboards', () => {
    expect(keyboardInset(844, 844, 0)).toBe(0);
    // URL bar collapsing moves the visual viewport by a few dozen px.
    expect(keyboardInset(844, 800, 0)).toBe(0);
    expect(keyboardInset(844, 500, 344)).toBe(0);
  });
});

describe('editorFontSize (#117)', () => {
  it('never lets Monaco run under 16px on phones (iOS focus zoom)', () => {
    expect(editorFontSize(14, 390)).toBe(16);
    expect(editorFontSize(13, 360)).toBe(16);
    expect(editorFontSize(12, 768)).toBe(16);
  });

  it('keeps the desktop density above the phone breakpoint', () => {
    expect(editorFontSize(14, 1440)).toBe(14);
    expect(editorFontSize(12, 769)).toBe(12);
  });
});

describe('installVisualViewportVars (#117)', () => {
  function fakeWindow() {
    const listeners = new Map<string, Set<() => void>>();
    const vv = {
      height: 844,
      offsetTop: 0,
      addEventListener: (t: string, fn: () => void) => {
        if (!listeners.has(t)) listeners.set(t, new Set());
        listeners.get(t)!.add(fn);
      },
      removeEventListener: (t: string, fn: () => void) => {
        listeners.get(t)?.delete(fn);
      },
    };
    const win = {
      innerHeight: 844,
      visualViewport: vv,
      addEventListener: vv.addEventListener,
      removeEventListener: vv.removeEventListener,
      document: { documentElement: document.createElement('html') },
    };
    const fire = (t: string) => listeners.get(t)?.forEach(fn => fn());
    return { win, vv, fire };
  }

  it('publishes the visible height and keyboard inset, then cleans up', () => {
    const { win, vv, fire } = fakeWindow();
    const cleanup = installVisualViewportVars(win);
    const root = win.document.documentElement;
    expect(root.style.getPropertyValue('--ap-vv-height')).toBe('844px');
    expect(root.style.getPropertyValue('--ap-kb-inset')).toBe('0px');
    expect(root.classList.contains('ap-keyboard-open')).toBe(false);

    vv.height = 500; // keyboard opens
    fire('resize');
    expect(root.style.getPropertyValue('--ap-vv-height')).toBe('500px');
    expect(root.style.getPropertyValue('--ap-kb-inset')).toBe('344px');
    expect(root.classList.contains('ap-keyboard-open')).toBe(true);

    vv.height = 844; // keyboard closes
    fire('resize');
    expect(root.style.getPropertyValue('--ap-kb-inset')).toBe('0px');
    expect(root.classList.contains('ap-keyboard-open')).toBe(false);

    cleanup();
    expect(root.style.getPropertyValue('--ap-vv-height')).toBe('');
    expect(root.style.getPropertyValue('--ap-kb-inset')).toBe('');
  });

  it('is a no-op without visualViewport (CSS 100dvh fallback)', () => {
    const { win } = fakeWindow();
    const cleanup = installVisualViewportVars({ ...win, visualViewport: null });
    expect(win.document.documentElement.style.getPropertyValue('--ap-vv-height')).toBe('');
    cleanup();
  });
});
