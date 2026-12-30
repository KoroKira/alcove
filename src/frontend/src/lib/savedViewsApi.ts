/**
 * Pinned saved views (#541): thin client over ``/api/saved-views``.
 *
 * ``filters`` is the exact, allowlisted shape the backend accepts
 * (``application.saved_views``) -- the same keys ``GET /api/pad/index``
 * reads (folder, pad_type, tag, status, verification, title_query,
 * sort, workspace scope). Reopening a view never replays a stored
 * result: the dashboard takes this dict back into its own filter
 * state and re-issues the normal paginated library query, so a view
 * can never show more than the owner's current access allows.
 */
import { api, ApiError } from '../api/client';

export interface SavedViewFilters {
  workspace_id?: string | null;
  folder?: string | null;
  pad_type?: string | null;
  tag?: string | null;
  status?: 'saved' | 'empty' | 'ready' | null;
  verification?: 'verified' | 'expired' | 'needs_review' | null;
  title_query?: string | null;
  sort?: string | null;
}

export interface SavedView {
  id: string;
  name: string;
  filters: SavedViewFilters;
  pinned: boolean;
  position: number;
  created_at: string | null;
  updated_at: string | null;
}

export function savedViewErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiError && err.message) return err.message;
  return fallback;
}

export async function listSavedViews(): Promise<{ views: SavedView[]; maxViews: number }> {
  const result = await api.get<{ views?: SavedView[]; max_views?: number }>('/api/saved-views');
  return {
    views: Array.isArray(result.views) ? result.views : [],
    maxViews: typeof result.max_views === 'number' ? result.max_views : 30,
  };
}

export async function createSavedView(
  name: string, filters: SavedViewFilters, pinned = true,
): Promise<SavedView> {
  const result = await api.post<{ view: SavedView }>('/api/saved-views', {
    body: { name, filters, pinned },
  });
  return result.view;
}

export async function updateSavedView(
  id: string,
  patch: { name?: string; pinned?: boolean; filters?: SavedViewFilters },
): Promise<SavedView> {
  const result = await api.patch<{ view: SavedView }>(
    `/api/saved-views/${encodeURIComponent(id)}`, { body: patch },
  );
  return result.view;
}

export async function deleteSavedView(id: string): Promise<void> {
  await api.delete(`/api/saved-views/${encodeURIComponent(id)}`);
}
