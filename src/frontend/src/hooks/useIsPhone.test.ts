import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useIsPhone } from './useIsPhone';

function mockMatchMedia(initial: boolean) {
  let listener: ((e: MediaQueryListEvent) => void) | null = null;
  const mq = {
    matches: initial,
    media: '(max-width: 768px)',
    addEventListener: (_: string, fn: (e: MediaQueryListEvent) => void) => { listener = fn; },
    removeEventListener: vi.fn(),
  };
  vi.stubGlobal('matchMedia', vi.fn(() => mq));
  return { mq, fire: (matches: boolean) => act(() => listener?.({ matches } as MediaQueryListEvent)) };
}

afterEach(() => vi.unstubAllGlobals());

describe('useIsPhone', () => {
  it('is true at phone width and follows breakpoint changes', () => {
    const { fire } = mockMatchMedia(true);
    const { result } = renderHook(() => useIsPhone());
    expect(result.current).toBe(true);
    fire(false);
    expect(result.current).toBe(false);
  });

  it('is false on desktop width', () => {
    mockMatchMedia(false);
    const { result } = renderHook(() => useIsPhone());
    expect(result.current).toBe(false);
  });
});
