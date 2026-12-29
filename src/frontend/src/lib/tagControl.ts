/** Minimal tag-control client (#491) shared by TagControl and the
 *  multi-format quiz generator's source picker (#496): the caller's
 *  own tags with pad counts, owner-scoped server-side. */
import { api } from '../api/client';

export interface TagInfo {
  tag: string;
  count: number;
  pinned: boolean;
}

export async function listTags(limit = 50): Promise<{ tags: TagInfo[]; total: number }> {
  return api.get(`/api/tag-control/tags?limit=${limit}&offset=0`);
}
