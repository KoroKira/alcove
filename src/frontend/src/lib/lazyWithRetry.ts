import { lazy, type ComponentType, type LazyExoticComponent } from 'react';
import {
  isChunkLoadError,
  recoverFromChunkError,
  registerLazyRetry,
} from './staleBundleRecovery';

/**
 * Lazy import with bounded retries (2026-12-18 GraphView incident).
 *
 * A transient network / service-worker / edge failure on one chunk
 * stylesheet used to go straight to the crash screen when the
 * auto-reload guard had already been spent on another chunk. Here
 * the import itself is retried twice with a short delay first, so
 * a transient failure is absorbed with no reload and no crash.
 * Only when every attempt fails do we escalate to the guarded
 * auto-reload (`recoverFromChunkError`, per-asset + capped); if
 * that claim is refused the original error is rethrown for the
 * error boundary.
 *
 * Two Vite subtleties:
 * - `vite:preloadError` + `preventDefault()` makes the preload
 *   promise resolve even though the CSS never loaded, so the
 *   import can "succeed" with a missing stylesheet. We listen for
 *   the event during each attempt and treat a captured preload
 *   error as a failed attempt. `registerLazyRetry` tells the
 *   global handler to leave this view's errors to us.
 * - The same preventDefault path (or a partially cached module)
 *   can resolve to `undefined` / a module without a component.
 *   That is a load failure, never a valid component.
 */

export interface LazyRetryOptions {
  /** Extra attempts after the first (default 2). */
  retries?: number;
  /** Delay before each retry, ms (default [300, 900]). */
  delaysMs?: number[];
  sleep?: (ms: number) => Promise<void>;
  /** Escalation when all attempts fail; returns true if a reload was claimed. */
  recover?: (error: unknown) => boolean;
  /** Event target for vite:preloadError capture (tests). */
  target?: Pick<Window, 'addEventListener' | 'removeEventListener'>;
}

type ModuleWithDefault<T> = { default: T };

function isValidModule<T>(mod: unknown): mod is ModuleWithDefault<T> {
  if (!mod || typeof mod !== 'object') return false;
  const component = (mod as ModuleWithDefault<unknown>).default;
  // Function components, classes, memo/forwardRef exotic objects.
  return typeof component === 'function' || (typeof component === 'object' && component !== null);
}

export async function importWithRetry<T>(
  factory: () => Promise<ModuleWithDefault<T>>,
  viewName: string,
  options: LazyRetryOptions = {},
): Promise<ModuleWithDefault<T>> {
  const retries = options.retries ?? 2;
  const delaysMs = options.delaysMs ?? [300, 900];
  const sleep =
    options.sleep ?? ((ms: number) => new Promise<void>((r) => window.setTimeout(r, ms)));
  const recover = options.recover ?? ((error: unknown) => recoverFromChunkError(error));
  const target = options.target ?? window;

  const unregister = registerLazyRetry(viewName);
  let lastError: unknown = null;
  try {
    for (let attempt = 0; attempt <= retries; attempt += 1) {
      if (attempt > 0) {
        await sleep(delaysMs[Math.min(attempt - 1, delaysMs.length - 1)] ?? 300);
      }
      let preloadError: unknown = null;
      const onPreloadError = (event: Event) => {
        const payload = (event as Event & { payload?: unknown }).payload;
        // Only claim errors for this view; others keep their own path.
        const message = payload instanceof Error ? payload.message : String(payload ?? '');
        if (message.toLowerCase().includes(viewName.toLowerCase())) {
          preloadError = payload ?? new Error(`Unable to preload ${viewName}`);
        }
      };
      target.addEventListener('vite:preloadError', onPreloadError);
      try {
        const mod: unknown = await factory();
        if (preloadError) throw preloadError;
        if (!isValidModule<T>(mod)) {
          throw new Error(
            `Unable to preload ${viewName}: import resolved without a component`,
          );
        }
        return mod;
      } catch (error) {
        lastError = error;
      } finally {
        target.removeEventListener('vite:preloadError', onPreloadError);
      }
    }
  } finally {
    unregister();
  }

  // Every attempt failed. A chunk-load failure gets one guarded
  // auto-reload; while it is on its way, keep Suspense pending
  // instead of flashing the crash screen.
  if (isChunkLoadError(lastError) && recover(lastError)) {
    return new Promise<ModuleWithDefault<T>>(() => undefined);
  }
  throw lastError;
}

/** `React.lazy` + `importWithRetry`, named for guard matching. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- mirrors React.lazy signature
export function lazyWithRetry<T extends ComponentType<any>>(
  factory: () => Promise<ModuleWithDefault<T>>,
  viewName: string,
  options: LazyRetryOptions = {},
): LazyExoticComponent<T> {
  return lazy(() => importWithRetry(factory, viewName, options));
}
