/**
 * Recovery from a stale cached bundle after a deploy.
 *
 * Regression (2026-12-18, Mac): a page still running the previous
 * build (old `index-*.js` shell kept by the service worker) lazily
 * requested a chunk stylesheet the new deploy had already deleted
 * (`/assets/katex-*.css` -> 404). Vite surfaces that as a
 * `vite:preloadError` event and, unhandled, the user got the raw
 * "Unable to preload CSS ..." crash screen; a manual reload fixed it.
 *
 * Fix: on the first preload error, ask the service worker to update
 * (so the reload is served the new shell, not the precached old one)
 * and reload automatically exactly once. A timestamped sessionStorage
 * guard makes the reload anti-loop: a second preload error inside
 * the window is NOT swallowed, so the normal error screen shows
 * instead of reloading forever. If sessionStorage is unavailable we
 * cannot prove the reload is unique, so we do not auto-reload.
 */

export const STALE_BUNDLE_RELOAD_KEY = 'alcove:stale-bundle-reload-at';
export const STALE_BUNDLE_RELOAD_WINDOW_MS = 5 * 60 * 1000;

type StorageLike = Pick<Storage, 'getItem' | 'setItem'>;

/**
 * Claim the single automatic reload. Returns true (and records the
 * timestamp) when no auto-reload happened inside the window.
 */
export function claimStaleBundleReload(
  storage: StorageLike,
  now: number = Date.now(),
): boolean {
  try {
    const raw = storage.getItem(STALE_BUNDLE_RELOAD_KEY);
    const last = raw === null ? Number.NaN : Number(raw);
    if (Number.isFinite(last) && Math.abs(now - last) < STALE_BUNDLE_RELOAD_WINDOW_MS) {
      return false;
    }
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

export interface PreloadErrorRecoveryDeps {
  target?: Pick<Window, 'addEventListener' | 'removeEventListener'>;
  storage?: StorageLike;
  reload?: () => void;
  now?: () => number;
  updateServiceWorker?: () => Promise<void>;
  /** Cap on how long we wait for the SW update before reloading. */
  updateTimeoutMs?: number;
}

/**
 * Install the `vite:preloadError` handler. Returns an uninstaller.
 * The first error inside the guard window is swallowed
 * (`preventDefault`) and recovered by one reload; a repeat error is
 * left alone so the error boundary can show its message.
 */
export function installPreloadErrorRecovery(
  deps: PreloadErrorRecoveryDeps = {},
): () => void {
  const target = deps.target ?? window;
  const reload = deps.reload ?? (() => window.location.reload());
  const now = deps.now ?? (() => Date.now());
  const update = deps.updateServiceWorker ?? updateServiceWorker;
  const updateTimeoutMs = deps.updateTimeoutMs ?? 3000;
  let recovering = false;

  const onPreloadError = (event: Event) => {
    if (recovering) {
      // A second chunk failed while the recovery reload is already
      // on its way: swallow it too, the reload supersedes both.
      event.preventDefault();
      return;
    }
    let storage: StorageLike | undefined = deps.storage;
    if (!storage) {
      try {
        storage = window.sessionStorage;
      } catch {
        storage = undefined;
      }
    }
    if (!storage || !claimStaleBundleReload(storage, now())) {
      // Repeat failure inside the window (or no way to prove the
      // reload would be unique): let the error surface.
      return;
    }
    event.preventDefault();
    recovering = true;
    console.warn(
      '[alcove] A chunk from a previous build failed to load; ' +
        'updating the service worker and reloading once for the fresh build.',
    );
    const timeout = new Promise<void>((resolve) => {
      window.setTimeout(resolve, updateTimeoutMs);
    });
    void Promise.race([Promise.resolve().then(update), timeout])
      .catch(() => undefined)
      .then(() => reload());
  };

  target.addEventListener('vite:preloadError', onPreloadError);
  return () => target.removeEventListener('vite:preloadError', onPreloadError);
}
