import { describe, expect, it, vi } from 'vitest';
import {
  claimServiceWorkerReload,
  installServiceWorkerAutoUpdate,
  SW_UPDATE_RELOAD_DELAY_MS,
  SW_UPDATE_RELOAD_GUARD_MS,
} from './serviceWorkerUpdate';

function fakeStorage(initial: Record<string, string> = {}) {
  const map = new Map(Object.entries(initial));
  return {
    map,
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => {
      map.set(key, value);
    },
  };
}

function fakeContainer(controller: unknown) {
  const listeners = new Map<string, () => void>();
  const update = vi.fn(async () => undefined);
  return {
    controller,
    update,
    listeners,
    addEventListener: (type: string, listener: () => void) => {
      listeners.set(type, listener);
    },
    getRegistration: async () => ({ update }),
    fireControllerChange: () => listeners.get('controllerchange')?.(),
  };
}

describe('claimServiceWorkerReload', () => {
  it('claims once per guard window', () => {
    const storage = fakeStorage();
    expect(claimServiceWorkerReload(storage, 1_000_000)).toBe(true);
    expect(claimServiceWorkerReload(storage, 1_000_000 + 1000)).toBe(false);
    expect(
      claimServiceWorkerReload(storage, 1_000_000 + SW_UPDATE_RELOAD_GUARD_MS),
    ).toBe(true);
  });

  it('refuses when storage throws', () => {
    const storage = {
      getItem: () => {
        throw new Error('denied');
      },
      setItem: () => undefined,
    };
    expect(claimServiceWorkerReload(storage, 1)).toBe(false);
  });
});

describe('installServiceWorkerAutoUpdate', () => {
  it('reloads (delayed, once) when a new worker takes over a controlled page', () => {
    const container = fakeContainer({ scriptURL: '/sw.js' });
    const reload = vi.fn();
    const timers: Array<{ fn: () => void; ms: number }> = [];
    installServiceWorkerAutoUpdate({
      container,
      storage: fakeStorage(),
      reload,
      now: () => 5_000_000,
      setTimeoutFn: (fn, ms) => timers.push({ fn, ms }),
      addVisibilityListener: () => undefined,
      addFocusListener: () => undefined,
    });
    container.fireControllerChange();
    container.fireControllerChange();
    expect(timers).toHaveLength(1);
    expect(timers[0]?.ms).toBe(SW_UPDATE_RELOAD_DELAY_MS);
    expect(reload).not.toHaveBeenCalled();
    timers[0]?.fn();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('does not reload on first install (page was not controlled)', () => {
    const container = fakeContainer(null);
    const timers: unknown[] = [];
    installServiceWorkerAutoUpdate({
      container,
      storage: fakeStorage(),
      reload: vi.fn(),
      setTimeoutFn: (fn, ms) => timers.push({ fn, ms }),
      addVisibilityListener: () => undefined,
      addFocusListener: () => undefined,
    });
    container.fireControllerChange();
    expect(timers).toHaveLength(0);
  });

  it('checks for an update on return to foreground, throttled', async () => {
    const container = fakeContainer({ scriptURL: '/sw.js' });
    let visibilityListener: (() => void) | undefined;
    let focusListener: (() => void) | undefined;
    let clock = 10_000_000;
    installServiceWorkerAutoUpdate({
      container,
      storage: fakeStorage(),
      reload: vi.fn(),
      now: () => clock,
      isVisible: () => true,
      addVisibilityListener: (listener) => {
        visibilityListener = listener;
      },
      addFocusListener: (listener) => {
        focusListener = listener;
      },
    });
    visibilityListener?.();
    focusListener?.();
    await Promise.resolve();
    await Promise.resolve();
    expect(container.update).toHaveBeenCalledTimes(1);
    clock += 61_000;
    focusListener?.();
    await Promise.resolve();
    await Promise.resolve();
    expect(container.update).toHaveBeenCalledTimes(2);
  });
});
