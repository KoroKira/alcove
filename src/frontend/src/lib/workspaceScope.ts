/**
 * Workspace filter scope (#62, UI lot).
 *
 * Strict model (Guilhem, 2026-12-16): one pad = one workspace,
 * never shared between spaces. The backend scopes pad/search/RAG
 * reads when a `workspace_id` is supplied (non-member = 404);
 * `null` ("Tous") is the deliberate global view across every home,
 * a workspace id narrows lists/search to that single home, and pad
 * creation while a workspace is selected lands in that workspace.
 *
 * The choice persists locally (this browser) so a reload keeps the
 * filter; the server-side `active_workspace_id` is still updated
 * when a workspace is picked, but picking "Tous" is a purely local
 * un-filter and never rewrites server state (creation then falls
 * back to the active/default workspace server-side).
 */

export const WORKSPACE_SCOPE_KEY = 'alcove-workspace-scope';
export const WORKSPACE_CHANGED_EVENT = 'alcove:workspace-changed';

/** Selected workspace id, or null for "Tous" (unscoped, legacy). */
export function getWorkspaceScope(): string | null {
  try {
    const raw = localStorage.getItem(WORKSPACE_SCOPE_KEY);
    if (!raw || raw === 'all') return null;
    return raw;
  } catch {
    return null;
  }
}

/** Persist the selection (null = Tous) and broadcast the change. */
export function setWorkspaceScope(id: string | null): void {
  try {
    if (id) localStorage.setItem(WORKSPACE_SCOPE_KEY, id);
    else localStorage.removeItem(WORKSPACE_SCOPE_KEY);
  } catch {
    // Private mode / storage disabled: the event still updates the UI
    // for this session, it just will not survive a reload.
  }
  window.dispatchEvent(
    new CustomEvent(WORKSPACE_CHANGED_EVENT, { detail: { id } }),
  );
}

/**
 * Append `?workspace_id=` to a path when scoped; return the path
 * byte-identical when unscoped so "Tous" keeps the exact legacy
 * request (and its cache keys).
 */
export function withWorkspaceScope(
  path: string,
  workspaceId: string | null = getWorkspaceScope(),
): string {
  if (!workspaceId) return path;
  const sep = path.includes('?') ? '&' : '?';
  return `${path}${sep}workspace_id=${encodeURIComponent(workspaceId)}`;
}

/**
 * Intersect a pad list with the ids the scoped backend read returned.
 * `ids === null` means unscoped (or not loaded yet): the list is
 * returned as-is, never emptied while the scoped fetch is in flight.
 */
export function filterByWorkspaceIds<T extends { id: string }>(
  items: T[],
  ids: ReadonlySet<string> | null,
): T[] {
  if (!ids) return items;
  return items.filter((item) => ids.has(item.id));
}
