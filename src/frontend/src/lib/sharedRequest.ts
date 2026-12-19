import { apiRequest } from '../api/client';

/**
 * Shared GET deduplication (perf lot 2026-12-19).
 *
 * The sidebar mounts some widgets twice (collapsed rail + expanded
 * panel, one hidden by CSS), so their boot fetches fired twice —
 * measured /api/notifications x4 and /api/workspaces x2 on a cold
 * dashboard load, each with its own 60 s poll. Concurrent identical
 * GETs now share one in-flight request, and a short TTL absorbs
 * remount bursts. Mutations must invalidate their path.
 */

interface Entry {
  promise: Promise<unknown>;
  expiresAt: number;
}

const cache = new Map<string, Entry>();

export function sharedGet<T>(path: string, ttlMs = 2000): Promise<T> {
  const now = Date.now();
  const hit = cache.get(path);
  if (hit && hit.expiresAt > now) return hit.promise as Promise<T>;
  const promise = apiRequest<T>(path).catch((error) => {
    cache.delete(path);
    throw error;
  });
  cache.set(path, { promise, expiresAt: now + ttlMs });
  return promise;
}

export function invalidateSharedGet(path: string): void {
  cache.delete(path);
}
