import { OFFLINE_PAD_CACHE, OFFLINE_USER_CACHE } from './offlineCachePolicy';

const PRIVATE_API_CACHES = [OFFLINE_USER_CACHE, OFFLINE_PAD_CACHE] as const;

/** Remove cached authenticated API responses after the session has ended. */
export async function clearPrivateApiCaches(
  storage?: Pick<CacheStorage, 'delete'>,
): Promise<void> {
  const target = storage ?? (typeof caches === 'undefined' ? undefined : caches);
  if (!target) return;
  await Promise.all(PRIVATE_API_CACHES.map(name => target.delete(name)));
}
