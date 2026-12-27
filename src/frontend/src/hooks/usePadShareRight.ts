import { useEffect, useState } from 'react';
import { apiV1 } from '../api/client';

/**
 * Share-management right on a pad (#63): owner or admin.
 *
 * - 'allowed'  owner (known synchronously) or my-role answered owner/admin
 * - 'denied'   my-role answered another role (viewer, commenter, editor…)
 * - 'loading'  my-role in flight
 * - 'error'    my-role failed (#453): the right is unknown, callers show a
 *              disabled entry with an "unavailable" mention and never open
 *              the share dialog (fail-closed).
 *
 * Successful answers are cached briefly per user+pad: opening the menu
 * twice in a row must not refetch, but a role change shows up within a
 * minute. Errors are not cached, so the next opening retries.
 */
export type PadShareRight = 'allowed' | 'denied' | 'loading' | 'error';

const shareRoleCache = new Map<string, { canShare: boolean; at: number }>();
const SHARE_ROLE_TTL_MS = 60_000;

interface Options {
  padId: string;
  currentUserId?: string | undefined;
  ownerId?: string | undefined;
  /** Caller already knows the right (tests, explicit prop): no fetch. */
  known?: boolean | undefined;
}

export function usePadShareRight({ padId, currentUserId, ownerId, known }: Options): PadShareRight {
  const isOwner = Boolean(currentUserId && ownerId && currentUserId === ownerId);
  const skip = isOwner || known !== undefined;
  const [resolved, setResolved] = useState<{ key: string; right: PadShareRight } | null>(null);
  const cacheKey = `${currentUserId ?? ''}:${padId}`;

  useEffect(() => {
    if (skip) return;
    const cached = shareRoleCache.get(cacheKey);
    if (cached && Date.now() - cached.at < SHARE_ROLE_TTL_MS) {
      setResolved({ key: cacheKey, right: cached.canShare ? 'allowed' : 'denied' });
      return;
    }
    let cancelled = false;
    setResolved({ key: cacheKey, right: 'loading' });
    apiV1.myPadRole(padId)
      .then(answer => {
        // role null = confirmed "no role" (denied); a missing field means
        // the answer is unusable, so the right stays unknown (error).
        if (!answer || typeof answer !== 'object' || !('role' in answer)) {
          throw new Error('my-role: no role in answer');
        }
        const { role } = answer;
        const canShare = role === 'admin' || role === 'owner';
        shareRoleCache.set(cacheKey, { canShare, at: Date.now() });
        if (!cancelled) setResolved({ key: cacheKey, right: canShare ? 'allowed' : 'denied' });
      })
      .catch(() => { if (!cancelled) setResolved({ key: cacheKey, right: 'error' }); });
    return () => { cancelled = true; };
  }, [skip, cacheKey, padId]);

  if (isOwner) return 'allowed';
  if (known !== undefined) return known ? 'allowed' : 'denied';
  // Keyed by pad: a pad switch never inherits the previous pad's answer.
  return resolved?.key === cacheKey ? resolved.right : 'loading';
}
