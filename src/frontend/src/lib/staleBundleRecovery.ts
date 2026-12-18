/**
 * Recovery from stale / transiently failing lazy chunks.
 *
 * Incidents:
 * - 2026-12-18 (Mac, katex CSS): a page still running the previous
 *   build lazily requested a chunk stylesheet the new deploy had
 *   deleted -> `vite:preloadError` -> raw crash screen.
 * - 2026-12-18 23:19 (Mac, GraphView CSS): the asset existed in the
 *   current and previous images and answered 200; the failure was
 *   transient (network / service worker / edge). The first fix used
 *   ONE global sessionStorage guard (1 auto-reload / 5 min): with
 *   frequent deploys, a recent auto-reload for another chunk made
 *   the guard refuse this one and the error reached the crash screen.
 *
 * Fix, in layers:
 * 1. Per-asset guard: the same asset may auto-reload once per
 *    10 minutes, with a global cap of 3 recoveries per 10 minutes.
 *    A different chunk failing after a recent auto-reload still
 *    recovers; a genuinely broken asset cannot loop forever.
 * 2. `lazyWithRetry` (lib/lazyWithRetry.ts) retries the import
 *    itself first, so a transient failure is absorbed with no reload
 *    at all. While such a retry is in flight for a named view, this
 *    handler only records the preload error instead of reloading.
 * 3. Error boundaries call `recoverFromChunkError` for chunk-load
 *    errors, in case the Vite event was missed entirely.
 *
 * If sessionStorage is unavailable we cannot prove a reload is
 * bounded, so we do not auto-reload.
 */

export const STALE_BUNDLE_RELOAD_KEY = 'alcove:stale-bundle-reload-at';
export const STALE_BUNDLE_RECOVERIES_KEY = 'alcove:stale-bundle-recoveries';
export const STALE_BUNDLE_RELOAD_WINDOW_MS = 10 * 60 * 1000;
export const STALE_BUNDLE_MAX_RECOVERIES = 3;

type StorageLike = Pick<Storage, 'getItem' | 'setItem'>;

interface RecoveryRecord {
  asset: string;
  at: number;
}

const CHUNK_ERROR_PATTERNS = [
  /unable to preload/i,
  /failed to fetch dynamically imported module/i,
  /error loading dynamically imported module/i,
  /importing a module script failed/i,
  /chunkloaderror/i,
  /loading chunk [\w-]+ failed/i,
  /loading css chunk/i,
];

export function isChunkLoadError(error: unknown): boolean {
  if (!error) return false;
  const name = (error as { name?: unknown }).name;
  if (name === 'ChunkLoadError') return true;
  const message =
    error instanceof Error
      ? error.message
      : typeof error === 'string'
        ? error
        : String((error as { message?: unknown }).message ?? '');
  return CHUNK_ERROR_PATTERNS.some((pattern) => pattern.test(message));
}

/**
 * Stable per-asset key from an error: the hashed file name when the
 * message carries one (`GraphView-CCYVqHob.css`), so the same chunk
 * is recognised across messages, while different chunks never share
 * a guard slot. Falls back to a normalised message prefix.
 */
export function assetKeyFromError(error: unknown): string {
  const message =
    error instanceof Error
      ? error.message
      : typeof error === 'string'
        ? error
        : String((error as { message?: unknown } | null)?.message ?? '');
  const assetMatch = message.match(/([A-Za-z0-9_.-]+-[A-Za-z0-9_-]{6,}\.(?:js|css|mjs))/);
  if (assetMatch?.[1]) return assetMatch[1];
  const pathMatch = message.match(/\/assets\/([^\s'")]+)/);
  if (pathMatch?.[1]) return pathMatch[1];
  const normalised = message.trim().toLowerCase().replace(/\s+/g, ' ').slice(0, 80);
  return normalised || 'unknown-chunk';
}

function readRecoveries(storage: StorageLike, now: number): RecoveryRecord[] {
  const records: RecoveryRecord[] = [];
  try {
    const raw = storage.getItem(STALE_BUNDLE_RECOVERIES_KEY);
    if (raw) {
      const parsed: unknown = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        for (const entry of parsed) {
          const asset = (entry as RecoveryRecord)?.asset;
          const at = (entry as RecoveryRecord)?.at;
          if (typeof asset === 'string' && typeof at === 'number' && Number.isFinite(at)) {
            records.push({ asset, at });
          }
        }
      }
    }
  } catch {
    // Corrupt JSON: treat as no history rather than blocking recovery.
  }
  // Migrate the pre-2026-12-19 global guard: it counts toward the cap
  // (it was a real auto-reload) but must not block a different asset,
  // which is exactly the GraphView incident.
  try {
    const legacy = storage.getItem(STALE_BUNDLE_RELOAD_KEY);
    const legacyAt = legacy === null ? Number.NaN : Number(legacy);
    if (Number.isFinite(legacyAt) && !records.some((r) => r.at === legacyAt)) {
      records.push({ asset: 'legacy-global-guard', at: legacyAt });
    }
  } catch {
    // Ignore: the main history above is authoritative.
  }
  return records.filter((r) => Math.abs(now - r.at) < STALE_BUNDLE_RELOAD_WINDOW_MS);
}

/**
 * Claim an automatic reload for `asset`. Returns true (and records
 * the recovery) unless the same asset already recovered inside the
 * window or the global cap for the window is reached.
 */
export function claimStaleBundleReload(
  storage: StorageLike,
  now: number = Date.now(),
  asset: string = 'unknown-chunk',
): boolean {
  try {
    const records = readRecoveries(storage, now);
    if (records.some((r) => r.asset === asset)) return false;
    if (records.length >= STALE_BUNDLE_MAX_RECOVERIES) return false;
    records.push({ asset, at: now });
    storage.setItem(STALE_BUNDLE_RECOVERIES_KEY, JSON.stringify(records));
    // Keep the legacy key fresh for any older tab still running the
    // previous build: it will see a recent reload and not loop.
    storage.setItem(STALE_BUNDLE_RELOAD_KEY, String(now));
    return true;
  } catch {
    return false;
  }
}

/**
 * Best-effort service-worker update, waiting (briefly) for a newly
 * found worker to activate so the reload gets the fresh shell.
 * Resolves in every failure mode: the reload must happen regardless.
 */
export async function updateServiceWorker(): Promise<void> {
  try {
    if (!('serviceWorker' in navigator)) return;
    const registration = await navigator.serviceWorker.getRegistration();
    if (!registration) return;
    await registration.update();
    const pending = registration.installing ?? registration.waiting;
    if (!pending || pending.state === 'activated') return;
    await new Promise<void>((resolve) => {
      const onStateChange = () => {
        if (pending.state === 'activated' || pending.state === 'redundant') {
          pending.removeEventListener('statechange', onStateChange);
          resolve();
        }
      };
      pending.addEventListener('statechange', onStateChange);
      onStateChange();
    });
  } catch {
    // A failed update must never block the recovery reload.
  }
}

export interface ChunkRecoveryDeps {
  storage?: StorageLike;
  reload?: () => void;
  now?: () => number;
  updateServiceWorker?: () => Promise<void>;
  updateTimeoutMs?: number;
}

function resolveStorage(deps: ChunkRecoveryDeps): StorageLike | undefined {
  if (deps.storage) return deps.storage;
  try {
    return window.sessionStorage;
  } catch {
    return undefined;
  }
}

/**
 * Claim + perform the guarded recovery reload for a chunk error.
 * Returns synchronously whether the reload was claimed, so error
 * boundaries can show a "reloading" state instead of the crash
 * screen; the reload itself happens after the (capped) SW update.
 */
export function recoverFromChunkError(
  error: unknown,
  deps: ChunkRecoveryDeps = {},
): boolean {
  const storage = resolveStorage(deps);
  const now = deps.now ?? (() => Date.now());
  const asset = assetKeyFromError(error);
  if (!storage || !claimStaleBundleReload(storage, now(), asset)) {
    return false;
  }
  const reload = deps.reload ?? (() => window.location.reload());
  const update = deps.updateServiceWorker ?? updateServiceWorker;
  const updateTimeoutMs = deps.updateTimeoutMs ?? 3000;
  console.warn(
    `[alcove] Chunk ${asset} failed to load; updating the service ` +
      'worker and reloading for the fresh build.',
  );
  const timeout = new Promise<void>((resolve) => {
    window.setTimeout(resolve, updateTimeoutMs);
  });
  void Promise.race([Promise.resolve().then(update), timeout])
    .catch(() => undefined)
    .then(() => reload());
  return true;
}

/**
 * Views currently retrying their lazy import (lib/lazyWithRetry.ts).
 * A preload error for one of them is the retry's business: the
 * handler swallows it (so Vite does not throw) but does not claim a
 * reload; the retry either succeeds or escalates to
 * `recoverFromChunkError` itself. Matching is by view name appearing
 * in the asset key (`GraphView` in `GraphView-CCYVqHob.css`).
 */
const retryingViews = new Set<string>();

export function registerLazyRetry(viewName: string): () => void {
  retryingViews.add(viewName.toLowerCase());
  return () => {
    retryingViews.delete(viewName.toLowerCase());
  };
}

function isRetryingAsset(asset: string): boolean {
  const lower = asset.toLowerCase();
  for (const view of retryingViews) {
    if (lower.includes(view)) return true;
  }
  return false;
}

export interface PreloadErrorRecoveryDeps extends ChunkRecoveryDeps {
  target?: Pick<Window, 'addEventListener' | 'removeEventListener'>;
}

/**
 * Install the `vite:preloadError` handler. Returns an uninstaller.
 * A claimed error is swallowed (`preventDefault`) and recovered by
 * one reload; a repeat for the same asset (or beyond the cap) is
 * left alone so the lazy retry / error boundary can surface it.
 */
export function installPreloadErrorRecovery(
  deps: PreloadErrorRecoveryDeps = {},
): () => void {
  const target = deps.target ?? window;
  let recovering = false;

  const onPreloadError = (event: Event) => {
    if (recovering) {
      // A second chunk failed while the recovery reload is already
      // on its way: swallow it too, the reload supersedes both.
      event.preventDefault();
      return;
    }
    const payload = (event as Event & { payload?: unknown }).payload;
    const asset = assetKeyFromError(payload);
    if (isRetryingAsset(asset)) {
      // lazyWithRetry owns this failure: swallow so the import
      // resolves, the wrapper treats the captured error as a failed
      // attempt and retries / escalates itself.
      event.preventDefault();
      return;
    }
    if (!recoverFromChunkError(payload, deps)) {
      // Same asset already recovered recently, cap reached, or no
      // storage to prove boundedness: let the error surface.
      return;
    }
    event.preventDefault();
    recovering = true;
  };

  target.addEventListener('vite:preloadError', onPreloadError);
  return () => target.removeEventListener('vite:preloadError', onPreloadError);
}
