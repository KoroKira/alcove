import { describe, expect, it, vi } from 'vitest';
import {
  claimStaleBundleReload,
  installPreloadErrorRecovery,
  STALE_BUNDLE_RELOAD_KEY,
  STALE_BUNDLE_RELOAD_WINDOW_MS,
} from './staleBundleRecovery';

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

function dispatchPreloadError(): Event {
  const event = new Event('vite:preloadError', { cancelable: true });
  window.dispatchEvent(event);
  return event;
}

describe('claimStaleBundleReload', () => {
  it('claims the first reload and records a timestamp', () => {
    const storage = fakeStorage();
    expect(claimStaleBundleReload(storage, 1_000_000)).toBe(true);
    expect(storage.map.get(STALE_BUNDLE_RELOAD_KEY)).toBe('1000000');
  });

  it('refuses a second reload inside the anti-loop window', () => {
    const storage = fakeStorage({ [STALE_BUNDLE_RELOAD_KEY]: '1000000' });
    expect(claimStaleBundleReload(storage, 1_000_000 + 60_000)).toBe(false);
  });

  it('allows a new recovery after the window (a later deploy)', () => {
    const storage = fakeStorage({ [STALE_BUNDLE_RELOAD_KEY]: '1000000' });
    const later = 1_000_000 + STALE_BUNDLE_RELOAD_WINDOW_MS + 1;
    expect(claimStaleBundleReload(storage, later)).toBe(true);
    expect(storage.map.get(STALE_BUNDLE_RELOAD_KEY)).toBe(String(later));
  });

  it('ignores a corrupt stored timestamp', () => {
    const storage = fakeStorage({ [STALE_BUNDLE_RELOAD_KEY]: 'not-a-date' });
    expect(claimStaleBundleReload(storage, 2_000_000)).toBe(true);
  });

  it('refuses when storage throws (uniqueness cannot be proven)', () => {
    const storage = {
      getItem: () => {
        throw new Error('denied');
      },
      setItem: () => {
        throw new Error('denied');
      },
    };
    expect(claimStaleBundleReload(storage, 2_000_000)).toBe(false);
  });
});

describe('installPreloadErrorRecovery (stale chunk CSS after deploy)', () => {
  it('swallows the first preload error, updates the SW and reloads once', async () => {
    const storage = fakeStorage();
    const reload = vi.fn();
    const update = vi.fn(async () => undefined);
    const uninstall = installPreloadErrorRecovery({
      storage,
      reload,
      now: () => 5_000_000,
      updateServiceWorker: update,
    });
    try {
      const event = dispatchPreloadError();
      expect(event.defaultPrevented).toBe(true);
      await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
      expect(update).toHaveBeenCalledTimes(1);
      expect(storage.map.get(STALE_BUNDLE_RELOAD_KEY)).toBe('5000000');
    } finally {
      uninstall();
    }
  });

  it('lets a repeat preload error surface instead of looping', async () => {
    const storage = fakeStorage({
      [STALE_BUNDLE_RELOAD_KEY]: String(5_000_000 - 30_000),
    });
    const reload = vi.fn();
    const uninstall = installPreloadErrorRecovery({
      storage,
      reload,
      now: () => 5_000_000,
      updateServiceWorker: async () => undefined,
    });
    try {
      const event = dispatchPreloadError();
      // Not swallowed: the error boundary shows its message.
      expect(event.defaultPrevented).toBe(false);
      await new Promise((resolve) => setTimeout(resolve, 10));
      expect(reload).not.toHaveBeenCalled();
    } finally {
      uninstall();
    }
  });

  it('reloads even when the service-worker update hangs', async () => {
    const storage = fakeStorage();
    const reload = vi.fn();
    const uninstall = installPreloadErrorRecovery({
      storage,
      reload,
      now: () => 9_000_000,
      updateServiceWorker: () => new Promise<void>(() => undefined),
      updateTimeoutMs: 20,
    });
    try {
      dispatchPreloadError();
      await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    } finally {
      uninstall();
    }
  });

  it('reloads even when the service-worker update rejects', async () => {
    const storage = fakeStorage();
    const reload = vi.fn();
    const uninstall = installPreloadErrorRecovery({
      storage,
      reload,
      now: () => 9_500_000,
      updateServiceWorker: async () => {
        throw new Error('no registration');
      },
    });
    try {
      dispatchPreloadError();
      await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    } finally {
      uninstall();
    }
  });
});
