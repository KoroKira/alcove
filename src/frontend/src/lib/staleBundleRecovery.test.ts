import { describe, expect, it, vi } from 'vitest';
import {
  assetKeyFromError,
  claimStaleBundleReload,
  installPreloadErrorRecovery,
  isChunkLoadError,
  recoverFromChunkError,
  registerLazyRetry,
  STALE_BUNDLE_MAX_RECOVERIES,
  STALE_BUNDLE_RECOVERIES_KEY,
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

function dispatchPreloadError(message: string): Event {
  const event = new Event('vite:preloadError', { cancelable: true }) as Event & {
    payload?: unknown;
  };
  event.payload = new Error(message);
  window.dispatchEvent(event);
  return event;
}

const GRAPHVIEW = 'Unable to preload CSS for /assets/GraphView-CCYVqHob.css';
const KATEX = 'Unable to preload CSS for /assets/katex-AbCd1234.css';

describe('assetKeyFromError / isChunkLoadError', () => {
  it('extracts the hashed asset name', () => {
    expect(assetKeyFromError(new Error(GRAPHVIEW))).toBe('GraphView-CCYVqHob.css');
    expect(assetKeyFromError(new Error(KATEX))).toBe('katex-AbCd1234.css');
  });

  it('recognises chunk-load failures and only those', () => {
    expect(isChunkLoadError(new Error(GRAPHVIEW))).toBe(true);
    expect(
      isChunkLoadError(
        new Error('Failed to fetch dynamically imported module: /assets/x.js'),
      ),
    ).toBe(true);
    const named = new Error('boom');
    named.name = 'ChunkLoadError';
    expect(isChunkLoadError(named)).toBe(true);
    expect(isChunkLoadError(new Error('Cannot read properties of undefined'))).toBe(false);
    expect(isChunkLoadError(null)).toBe(false);
  });
});

describe('claimStaleBundleReload (per-asset guard)', () => {
  it('claims the first reload and records it', () => {
    const storage = fakeStorage();
    expect(claimStaleBundleReload(storage, 1_000_000, 'GraphView-CCYVqHob.css')).toBe(true);
    expect(storage.map.get(STALE_BUNDLE_RELOAD_KEY)).toBe('1000000');
    expect(JSON.parse(storage.map.get(STALE_BUNDLE_RECOVERIES_KEY) ?? '[]')).toEqual([
      { asset: 'GraphView-CCYVqHob.css', at: 1_000_000 },
    ]);
  });

  it('refuses the same asset again inside the window (anti-loop)', () => {
    const storage = fakeStorage();
    expect(claimStaleBundleReload(storage, 1_000_000, 'GraphView-CCYVqHob.css')).toBe(true);
    expect(claimStaleBundleReload(storage, 1_060_000, 'GraphView-CCYVqHob.css')).toBe(false);
  });

  it('GraphView incident: a different chunk still recovers after a recent auto-reload', () => {
    const storage = fakeStorage();
    // A first chunk already auto-reloaded 30 s ago (frequent deploys).
    expect(claimStaleBundleReload(storage, 1_000_000, 'katex-AbCd1234.css')).toBe(true);
    // The old global guard refused this; the per-asset guard must not.
    expect(claimStaleBundleReload(storage, 1_030_000, 'GraphView-CCYVqHob.css')).toBe(true);
  });

  it('legacy global guard counts toward the cap but blocks no specific asset', () => {
    const storage = fakeStorage({ [STALE_BUNDLE_RELOAD_KEY]: '1000000' });
    expect(claimStaleBundleReload(storage, 1_030_000, 'GraphView-CCYVqHob.css')).toBe(true);
  });

  it('enforces the global cap inside the window', () => {
    const storage = fakeStorage();
    for (let i = 0; i < STALE_BUNDLE_MAX_RECOVERIES; i += 1) {
      expect(claimStaleBundleReload(storage, 1_000_000 + i, `chunk${i}-AbCd1234.js`)).toBe(true);
    }
    expect(claimStaleBundleReload(storage, 1_000_100, 'other-AbCd1234.js')).toBe(false);
  });

  it('allows a new recovery after the window (a later deploy)', () => {
    const storage = fakeStorage();
    expect(claimStaleBundleReload(storage, 1_000_000, 'GraphView-CCYVqHob.css')).toBe(true);
    const later = 1_000_000 + STALE_BUNDLE_RELOAD_WINDOW_MS + 1;
    expect(claimStaleBundleReload(storage, later, 'GraphView-CCYVqHob.css')).toBe(true);
  });

  it('ignores corrupt stored history', () => {
    const storage = fakeStorage({
      [STALE_BUNDLE_RECOVERIES_KEY]: 'not-json',
      [STALE_BUNDLE_RELOAD_KEY]: 'not-a-date',
    });
    expect(claimStaleBundleReload(storage, 2_000_000, 'GraphView-CCYVqHob.css')).toBe(true);
  });

  it('refuses when storage throws (boundedness cannot be proven)', () => {
    const storage = {
      getItem: () => {
        throw new Error('denied');
      },
      setItem: () => {
        throw new Error('denied');
      },
    };
    expect(claimStaleBundleReload(storage, 2_000_000, 'GraphView-CCYVqHob.css')).toBe(false);
  });
});

describe('installPreloadErrorRecovery', () => {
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
      const event = dispatchPreloadError(GRAPHVIEW);
      expect(event.defaultPrevented).toBe(true);
      await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
      expect(update).toHaveBeenCalledTimes(1);
    } finally {
      uninstall();
    }
  });

  it('reproduction: GraphView preload error after a recent auto-reload recovers, not crashes', async () => {
    // Session state right after an earlier chunk auto-reloaded 30 s ago.
    const storage = fakeStorage();
    claimStaleBundleReload(storage, 5_000_000 - 30_000, 'katex-AbCd1234.css');
    const reload = vi.fn();
    const uninstall = installPreloadErrorRecovery({
      storage,
      reload,
      now: () => 5_000_000,
      updateServiceWorker: async () => undefined,
    });
    try {
      const event = dispatchPreloadError(GRAPHVIEW);
      expect(event.defaultPrevented).toBe(true);
      await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    } finally {
      uninstall();
    }
  });

  it('lets a repeat of the same asset surface instead of looping', async () => {
    const storage = fakeStorage();
    claimStaleBundleReload(storage, 5_000_000 - 30_000, 'GraphView-CCYVqHob.css');
    const reload = vi.fn();
    const uninstall = installPreloadErrorRecovery({
      storage,
      reload,
      now: () => 5_000_000,
      updateServiceWorker: async () => undefined,
    });
    try {
      const event = dispatchPreloadError(GRAPHVIEW);
      expect(event.defaultPrevented).toBe(false);
      await new Promise((resolve) => setTimeout(resolve, 10));
      expect(reload).not.toHaveBeenCalled();
    } finally {
      uninstall();
    }
  });

  it('leaves a retrying view to lazyWithRetry (no reload claim)', async () => {
    const storage = fakeStorage();
    const reload = vi.fn();
    const uninstall = installPreloadErrorRecovery({
      storage,
      reload,
      now: () => 5_000_000,
      updateServiceWorker: async () => undefined,
    });
    const unregister = registerLazyRetry('GraphView');
    try {
      const event = dispatchPreloadError(GRAPHVIEW);
      expect(event.defaultPrevented).toBe(true);
      await new Promise((resolve) => setTimeout(resolve, 10));
      expect(reload).not.toHaveBeenCalled();
      expect(storage.map.has(STALE_BUNDLE_RECOVERIES_KEY)).toBe(false);
    } finally {
      unregister();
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
      dispatchPreloadError(GRAPHVIEW);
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
      dispatchPreloadError(GRAPHVIEW);
      await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    } finally {
      uninstall();
    }
  });
});

describe('recoverFromChunkError (error-boundary path)', () => {
  it('claims synchronously and reloads after the SW update', async () => {
    const storage = fakeStorage();
    const reload = vi.fn();
    const claimed = recoverFromChunkError(new Error(GRAPHVIEW), {
      storage,
      reload,
      now: () => 7_000_000,
      updateServiceWorker: async () => undefined,
    });
    expect(claimed).toBe(true);
    await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
  });

  it('refuses a second claim for the same asset', () => {
    const storage = fakeStorage();
    const deps = {
      storage,
      reload: vi.fn(),
      now: () => 7_000_000,
      updateServiceWorker: async () => undefined,
    };
    expect(recoverFromChunkError(new Error(GRAPHVIEW), deps)).toBe(true);
    expect(recoverFromChunkError(new Error(GRAPHVIEW), deps)).toBe(false);
    // …but a different chunk is still recoverable.
    expect(recoverFromChunkError(new Error(KATEX), deps)).toBe(true);
  });
});
