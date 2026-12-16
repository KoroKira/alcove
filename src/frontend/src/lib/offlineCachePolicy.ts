/**
 * Offline reading policy (issue #53): which authenticated API reads the
 * service worker may keep for offline use, and for how long.
 *
 * Cache names/bounds are imported by vite.config.mts (Workbox runtime
 * caching) and privateApiCache (logout purge). The matchers below cannot
 * be imported there: Workbox serializes urlPattern callbacks into sw.js,
 * where an imported reference would be undefined. vite.config.mts repeats
 * them as self-contained literals and the unit test asserts the two stay
 * byte-identical, so they cannot drift apart silently.
 *
 * Deliberately narrow: only the reads needed to reopen a pad the user
 * already opened (pad list shell + pad content). History versions,
 * backlinks, previews, sharing, tokens, AI and every other API surface
 * are never cached. Writes are never cached (GET only, enforced in the
 * Workbox route) and are blocked client-side while offline (api/client).
 */

export const OFFLINE_USER_CACHE = 'api-user';
export const OFFLINE_PAD_CACHE = 'api-pads';

/**
 * Public build assets (hashed /assets/* chunks, /fonts/* Excalidraw
 * subsets) are NOT precached anymore: precaching every lazy chunk cost
 * 16.3 MiB at install (docs/BENCHMARK.md, 2026-12-16) for editors most
 * sessions never open. Only the app shell referenced by index.html is
 * precached; lazy chunks and fonts enter these runtime caches
 * (CacheFirst — hashed asset URLs are immutable) the first time they
 * are actually loaded online, so a pad opened online still reopens
 * offline, and one never opened does not pretend to. These caches hold
 * public code/fonts only, never API data, so they are not purged on
 * logout (privateApiCache); the bounds below keep old deploys' hashed
 * chunks from accumulating forever.
 */
export const OFFLINE_ASSET_CACHE = 'static-assets';
export const OFFLINE_FONT_CACHE = 'excalidraw-fonts';

/** Bounded eviction: Workbox's expiration plugin drops the oldest entries
 * past these caps and anything older than the max age, whichever first. */
export const OFFLINE_USER_CACHE_MAX_ENTRIES = 4;
export const OFFLINE_PAD_CACHE_MAX_ENTRIES = 60;
export const OFFLINE_CACHE_MAX_AGE_SECONDS = 7 * 24 * 60 * 60;

/** Runtime asset/font bounds: one full lazy set is ~450 chunks and
 * 234 font subsets; the caps hold that plus one deploy of churn. */
export const OFFLINE_ASSET_CACHE_MAX_ENTRIES = 600;
export const OFFLINE_FONT_CACHE_MAX_ENTRIES = 300;
export const OFFLINE_ASSET_CACHE_MAX_AGE_SECONDS = 30 * 24 * 60 * 60;

/** /api/pad/<segment> routes that are not a pad id. */
const RESERVED_PAD_SEGMENTS = new Set(['new', 'previews', 'daily']);

const PAD_READ_PATTERNS: readonly RegExp[] = [
  // Structured/document pad payload and its data/doc variants.
  /^\/api\/pad\/([^/]+)(?:\/(?:data|doc))?$/,
  // Canvas pad content (v1 read contract).
  /^\/api\/v1\/pads\/([^/]+)(?:\/content)?$/,
];

/** True for same-origin GET reads of one already-openable pad's content. */
export function isOfflinePadRead(url: URL, origin: string): boolean {
  if (url.origin !== origin) return false;
  for (const pattern of PAD_READ_PATTERNS) {
    const match = pattern.exec(url.pathname);
    if (match) return !RESERVED_PAD_SEGMENTS.has(match[1] ?? '');
  }
  return false;
}

/**
 * Shell reads cached alongside the pad list. Without auth/status the app
 * cannot tell a known session from a logged-out one offline and refuses
 * to load any cached pad; without app/config the read-only demo banner
 * (and its raised offline banner) disappears offline. Same sensitivity
 * class as users/me, same bounded cache, purged on logout, and
 * NetworkFirst means a reconnect always revalidates before trusting it.
 */
export const OFFLINE_SHELL_PATHS = ['/api/users/me', '/api/auth/status', '/api/app/config'] as const;

/** True for the pad-list shell reads (tabs, session, app config). */
export function isOfflineUserRead(url: URL, origin: string): boolean {
  return url.origin === origin
    && (OFFLINE_SHELL_PATHS as readonly string[]).includes(url.pathname);
}
