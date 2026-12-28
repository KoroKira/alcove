/**
 * Synchronized blocks (#464): a reusable source embedded in N pads.
 *
 * Host syntax is `![[sync:<uuid>]]` — by stable id, never by title, so
 * renaming the source cannot break an embed and two blocks may share a
 * title. The legacy `![[pad-name]]` transclusion is separate and
 * unchanged. Resolution is server-side (`POST /api/pad/sync-blocks/
 * resolve`) with the source pad's own rights: `unavailable` covers
 * forbidden, purged and never-existing alike (no title/content/
 * existence leak), `deleted` is the explicit tombstone shown only to
 * a caller who could read the block before it was trashed.
 */
import { maskCode } from './documentBlocks';

export type SyncBlockStatus = 'ok' | 'deleted' | 'unavailable';

export interface ResolvedSyncBlock {
  id: string;
  status: SyncBlockStatus;
  title?: string;
  content?: string;
  updated_at?: string | null;
  workspace_id?: string | null;
  can_write?: boolean;
}

export interface SyncBlockSummary {
  id: string;
  title: string;
  updated_at?: string | null;
  workspace_id?: string | null;
  can_write?: boolean;
}

const SYNC_REF_RE =
  /!\[\[sync:([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\]\]/g;
const SYNC_NAME_RE =
  /^sync:([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$/;

export const syncBlockSyntax = (id: string): string => `![[sync:${id}]]`;

/** Block id when the inside of `![[...]]` is a sync reference. */
export function syncBlockIdFromName(name: string): string | null {
  const match = SYNC_NAME_RE.exec(name.trim());
  return match?.[1] ? match[1].toLowerCase() : null;
}

/** Distinct referenced block ids in content, code left literal. */
export function findSyncBlockRefs(content: string): string[] {
  const ids = new Map<string, true>();
  for (const match of maskCode(content).text.matchAll(SYNC_REF_RE)) {
    if (match[1]) ids.set(match[1].toLowerCase(), true);
  }
  return [...ids.keys()];
}
