import { apiFetch } from '../api/client';
import { textList, textValue } from './textValue';
import type { Tab } from '../hooks/usePadTabs';
import { verificationFromWire, type VerificationStatus } from './padVerification';

/**
 * Paginated library reads (boot paginé, 2026-12-20).
 *
 * The shell, dashboard, sidebar and Cmd+K used to share one
 * whole-library list from GET /api/users/me (54.7 MB transferred
 * on a 100,054-pad fixture). They now page through
 * GET /api/pad/index (keyset cursor, SQL sort/filters, <=200
 * summaries per call) and read counters from
 * GET /api/pad/library-summary, so boot transfer is O(page),
 * never O(library).
 *
 * A tiny module cache lets the three surfaces share the exact
 * same first page/summary at boot instead of fetching it three
 * times; any pad mutation broadcasts LIBRARY_CHANGED_EVENT,
 * which clears the cache and makes mounted surfaces refetch
 * their first page. The cache holds at most a handful of pages
 * (bounded below), never the library.
 */

export const LIBRARY_CHANGED_EVENT = 'alcove:library-changed';

export type PadPageSort = 'updated' | 'created' | 'name' | 'type' | 'sidebar';

export interface PadPageParams {
  workspaceId?: string | null;
  folder?: string | null;
  padType?: string | null;
  tag?: string | null;
  status?: 'saved' | 'empty' | 'ready' | null;
  verification?: Exclude<VerificationStatus, 'unverified'> | null;
  titleQuery?: string | null;
  titleExact?: string | null;
  ids?: string[] | null;
  sort?: PadPageSort;
  cursor?: string | null;
  limit?: number;
  withTotal?: boolean;
}

export interface PadPage {
  items: Tab[];
  nextCursor: string | null;
  hasMore: boolean;
  total?: number;
}

export interface LibrarySummary {
  total: number;
  savedCount: number;
  folders: { folder: string | null; count: number }[];
  foldersTruncated: boolean;
  tags: { tag: string; count: number }[];
  tagsTruncated: boolean;
}

interface PadSummaryWire {
  id: string;
  display_name?: string;
  owner_id?: string;
  sharing_policy?: string;
  created_at?: string;
  updated_at?: string;
  theme?: string;
  is_scratch?: boolean;
  pad_type?: string;
  tags?: string[];
  folder?: string;
  thumbnail_url?: string;
  source_url?: string;
  source_type?: string;
  source_author?: string;
  source_transform?: string;
  ingested_at?: string;
  created_via?: string;
  verification?: {
    status?: string;
    verified_by_name?: string | null;
    verified_at?: string | null;
    expires_at?: string | null;
    stale_at?: string | null;
    verified_version_id?: string | null;
  } | null;
  workspace_id?: string;
}

/** One wire summary -> the Tab shape every surface already renders. */
export function tabFromSummary(pad: PadSummaryWire): Tab {
  const verification = verificationFromWire(pad.verification);
  return {
    id: pad.id,
    title: textValue(pad.display_name, 'Sans titre'),
    ownerId: pad.owner_id ?? '',
    sharingPolicy: (pad.sharing_policy as Tab['sharingPolicy']) || ('private' as Tab['sharingPolicy']),
    createdAt: pad.created_at ?? '',
    updatedAt: pad.updated_at ?? '',
    ...(pad.theme ? { theme: pad.theme as 'light' | 'dark' } : {}),
    isScratch: !!pad.is_scratch,
    padType: (pad.pad_type as Tab['padType']) || 'canvas',
    tags: textList(pad.tags),
    ...(textValue(pad.folder) ? { folder: textValue(pad.folder) } : {}),
    ...(pad.thumbnail_url ? { thumbnailUrl: pad.thumbnail_url } : {}),
    ...(pad.source_url ? { sourceUrl: pad.source_url } : {}),
    ...(pad.source_type ? { sourceType: pad.source_type } : {}),
    ...(pad.source_author ? { sourceAuthor: pad.source_author } : {}),
    ...(pad.source_transform ? { sourceTransform: pad.source_transform } : {}),
    ...(pad.ingested_at ? { ingestedAt: pad.ingested_at } : {}),
    ...(pad.created_via ? { createdVia: pad.created_via } : {}),
    ...(verification ? { verification } : {}),
    ...(pad.workspace_id ? { workspaceId: pad.workspace_id } : {}),
  };
}

const pageCache = new Map<string, Promise<PadPage>>();
const summaryCache = new Map<string, Promise<LibrarySummary>>();
const MAX_CACHED_PAGES = 24;

export function invalidateLibraryCache(): void {
  pageCache.clear();
  summaryCache.clear();
}

/** Broadcast after any pad mutation: caches drop, surfaces refetch. */
export function notifyLibraryChanged(): void {
  invalidateLibraryCache();
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(LIBRARY_CHANGED_EVENT));
  }
}

function pageUrl(params: PadPageParams): string {
  const q = new URLSearchParams();
  if (params.workspaceId) q.set('workspace_id', params.workspaceId);
  if (params.folder) q.set('folder', params.folder);
  if (params.padType) q.set('pad_type', params.padType);
  if (params.tag) q.set('tag', params.tag);
  if (params.status) q.set('status', params.status);
  if (params.verification) q.set('verification', params.verification);
  if (params.titleQuery) q.set('title_query', params.titleQuery);
  if (params.titleExact) q.set('title_exact', params.titleExact);
  if (params.ids) q.set('ids', params.ids.join(','));
  q.set('sort', params.sort ?? 'updated');
  if (params.cursor) q.set('cursor', params.cursor);
  q.set('limit', String(Math.max(1, Math.min(params.limit ?? 100, 200))));
  if (params.withTotal) q.set('with_total', '1');
  return `/api/pad/index?${q.toString()}`;
}

export function fetchPadPage(params: PadPageParams): Promise<PadPage> {
  const url = pageUrl(params);
  const cached = pageCache.get(url);
  if (cached) return cached;
  const promise = (async (): Promise<PadPage> => {
    const response = await apiFetch(url);
    if (!response.ok) throw new Error(`Pad page failed (HTTP ${response.status})`);
    const data = await response.json();
    if (!Array.isArray(data?.items)) throw new Error('Pad page malformed');
    return {
      items: data.items.map(tabFromSummary),
      nextCursor: data.next_cursor ?? null,
      hasMore: !!data.has_more,
      ...(typeof data.total === 'number' ? { total: data.total } : {}),
    };
  })();
  if (pageCache.size >= MAX_CACHED_PAGES) {
    // Oldest first: Map preserves insertion order.
    const oldest = pageCache.keys().next().value;
    if (oldest) pageCache.delete(oldest);
  }
  pageCache.set(url, promise);
  // A failed page must not poison the cache for the next attempt.
  promise.catch(() => {
    if (pageCache.get(url) === promise) pageCache.delete(url);
  });
  return promise;
}

export function fetchLibrarySummary(
  workspaceId?: string | null,
): Promise<LibrarySummary> {
  const key = workspaceId ?? '';
  const cached = summaryCache.get(key);
  if (cached) return cached;
  const promise = (async (): Promise<LibrarySummary> => {
    const url = workspaceId
      ? `/api/pad/library-summary?workspace_id=${encodeURIComponent(workspaceId)}`
      : '/api/pad/library-summary';
    const response = await apiFetch(url);
    if (!response.ok) throw new Error(`Library summary failed (HTTP ${response.status})`);
    const data = await response.json();
    if (typeof data?.total !== 'number') throw new Error('Library summary malformed');
    return {
      total: data.total,
      savedCount: data.saved_count ?? 0,
      folders: Array.isArray(data.folders) ? data.folders : [],
      foldersTruncated: !!data.folders_truncated,
      tags: Array.isArray(data.tags) ? data.tags : [],
      tagsTruncated: !!data.tags_truncated,
    };
  })();
  summaryCache.set(key, promise);
  promise.catch(() => {
    if (summaryCache.get(key) === promise) summaryCache.delete(key);
  });
  return promise;
}

/**
 * Overlay the shell's known tabs (optimistic renames/tags/folder
 * moves, the selected pad, a just-created pad) onto a server page:
 * a pad the shell already knows wins over the page copy, so an
 * optimistic edit is visible before the refetch lands. Pads only
 * in the page keep their server order; nothing is added or
 * removed here -- membership is the server's call.
 */
export function overlayKnownTabs(page: Tab[], known: Tab[]): Tab[] {
  if (known.length === 0) return page;
  const byId = new Map(known.map(tab => [tab.id, tab]));
  return page.map(tab => byId.get(tab.id) ?? tab);
}

/** Test isolation: drop cached pages/summary between renders. */
export function clearPadLibraryCache(): void {
  pageCache.clear();
  summaryCache.clear();
}
