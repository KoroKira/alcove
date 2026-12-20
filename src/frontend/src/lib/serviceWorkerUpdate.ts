/**
 * Service-worker auto-update, completed.
 *
 * vite-plugin-pwa is configured `registerType: 'autoUpdate'` but with
 * `injectRegister: 'inline'`: the inline snippet only *registers*
 * /sw.js, it never reloads the page when a new worker takes over
 * (that logic normally lives in the virtual register module). Combined
 * with `skipWaiting` + `clientsClaim`, a deploy therefore activated
 * the new worker under a page still running the previous build, and
 * an installed PWA resumed without navigation could keep the old
 * shell indefinitely ("the fix is deployed but my phone still does
 * the old thing", 2026-12-20).
 *
 * This completes the contract:
 * 1. When a *new* worker takes control of a page that was already
 *    controlled (an update, not the first install), reload once so
 *    the page runs the build the worker precached. The reload is
 *    delayed a few seconds so in-flight autosaves can flush, and a
 *    sessionStorage guard makes a reload loop impossible.
 * 2. On return to the foreground (PWA resume, tab refocus) ask the
 *    registration to check for an update, throttled: browsers only
 *    check on navigation / once a day otherwise, and a resumed PWA
 *    does not navigate.
 */

export const SW_UPDATE_RELOAD_KEY = 'alcove:sw-update-reload-at';
export const SW_UPDATE_RELOAD_GUARD_MS = 60 * 1000;
export const SW_UPDATE_CHECK_THROTTLE_MS = 60 * 1000;
export const SW_UPDATE_RELOAD_DELAY_MS = 2500;

interface ServiceWorkerContainerLike {
  controller: unknown;
  addEventListener: (type: string, listener: () => void) => void;
  getRegistration: () => Promise<
    { update: () => Promise<unknown> } | undefined
  >;
}

interface StorageLike {
  getItem: (key: string) => string | null;
  setItem: (key: string, value: string) => void;
}

export interface ServiceWorkerUpdateDeps {
  container?: ServiceWorkerContainerLike;
  storage?: StorageLike;
  reload?: () => void;
  now?: () => number;
  setTimeoutFn?: (fn: () => void, ms: number) => unknown;
  isVisible?: () => boolean;
  addVisibilityListener?: (listener: () => void) => void;
  addFocusListener?: (listener: () => void) => void;
}

/**
 * Claim the one automatic reload for a worker takeover. Returns true
 * (and records it) unless a reload already happened inside the guard
 * window, which would mean the new build is not settling.
 */
export function claimServiceWorkerReload(
  storage: StorageLike,
  now: number = Date.now(),
): boolean {
  try {
    const last = Number(storage.getItem(SW_UPDATE_RELOAD_KEY));
    if (Number.isFinite(last) && now - last < SW_UPDATE_RELOAD_GUARD_MS) {
      return false;
    }
    storage.setItem(SW_UPDATE_RELOAD_KEY, String(now));
    return true;
  } catch {
    // Without storage we cannot prove the reload is bounded.
    return false;
  }
}

export function installServiceWorkerAutoUpdate(
  deps: ServiceWorkerUpdateDeps = {},
): void {
  const container =
    deps.container ??
    (typeof navigator !== 'undefined' && 'serviceWorker' in navigator
      ? (navigator.serviceWorker as unknown as ServiceWorkerContainerLike)
      : undefined);
  if (!container) return;

  const now = deps.now ?? (() => Date.now());
  const reload = deps.reload ?? (() => window.location.reload());
  const setTimeoutFn =
    deps.setTimeoutFn ?? ((fn, ms) => window.setTimeout(fn, ms));
  const storage =
    deps.storage ??
    (() => {
      try {
        return window.sessionStorage;
      } catch {
        return undefined;
      }
    })();

  // First install also fires controllerchange (clientsClaim); only a
  // takeover of an already-controlled page means a new build landed
  // under a page running the previous one.
  const wasControlled = !!container.controller;
  let reloadScheduled = false;
  container.addEventListener('controllerchange', () => {
    if (!wasControlled || reloadScheduled || !storage) return;
    if (!claimServiceWorkerReload(storage, now())) return;
    reloadScheduled = true;
    console.warn(
      '[alcove] A new version took over; reloading to run it.',
    );
    setTimeoutFn(reload, SW_UPDATE_RELOAD_DELAY_MS);
  });

  let lastCheck = 0;
  const checkForUpdate = () => {
    const at = now();
    if (at - lastCheck < SW_UPDATE_CHECK_THROTTLE_MS) return;
    lastCheck = at;
    void container
      .getRegistration()
      .then((registration) => registration?.update())
      .catch(() => undefined);
  };
  const isVisible =
    deps.isVisible ??
    (() => typeof document === 'undefined' || document.visibilityState === 'visible');
  const addVisibilityListener =
    deps.addVisibilityListener ??
    ((listener) => document.addEventListener('visibilitychange', listener));
  const addFocusListener =
    deps.addFocusListener ??
    ((listener) => window.addEventListener('focus', listener));
  addVisibilityListener(() => {
    if (isVisible()) checkForUpdate();
  });
  addFocusListener(checkForUpdate);
}
