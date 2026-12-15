import { act, renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { useNetworkStatus } from './useNetworkStatus';

const setOnLine = (value: boolean) => {
  Object.defineProperty(window.navigator, 'onLine', { configurable: true, get: () => value });
};

describe('useNetworkStatus', () => {
  it('reports offline/online transitions and resyncs once per reconnect', () => {
    setOnLine(true);
    const onReconnect = vi.fn();
    const { result } = renderHook(() => useNetworkStatus(onReconnect));
    expect(result.current.isOffline).toBe(false);

    act(() => { window.dispatchEvent(new Event('online')); });
    expect(onReconnect).not.toHaveBeenCalled();

    setOnLine(false);
    act(() => { window.dispatchEvent(new Event('offline')); });
    expect(result.current.isOffline).toBe(true);

    setOnLine(true);
    act(() => { window.dispatchEvent(new Event('online')); });
    expect(result.current.isOffline).toBe(false);
    expect(onReconnect).toHaveBeenCalledTimes(1);

    act(() => { window.dispatchEvent(new Event('online')); });
    expect(onReconnect).toHaveBeenCalledTimes(1);
    setOnLine(true);
  });

  it('starts offline when the browser already is, and resyncs on return', () => {
    setOnLine(false);
    const onReconnect = vi.fn();
    const { result } = renderHook(() => useNetworkStatus(onReconnect));
    expect(result.current.isOffline).toBe(true);

    setOnLine(true);
    act(() => { window.dispatchEvent(new Event('online')); });
    expect(result.current.isOffline).toBe(false);
    expect(onReconnect).toHaveBeenCalledTimes(1);
  });
});
