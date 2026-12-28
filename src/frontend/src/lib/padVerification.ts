/**
 * Dated pad verification (#465) client.
 *
 * Status is derived server-side from the stored facts; the client
 * only renders it. Verifying is a human session gesture (the API
 * has no token/MCP route for it), so these calls ride the cookie
 * session like every other pad write.
 */
import { apiFetch } from '../api/client';

export type VerificationStatus =
  | 'unverified' | 'verified' | 'expired' | 'needs_review';

export interface PadVerification {
  status: Exclude<VerificationStatus, 'unverified'>;
  verifiedByName?: string;
  verifiedAt?: string;
  expiresAt?: string;
  staleAt?: string;
  verifiedVersionId?: string;
}

export interface VerificationDiff {
  kind: 'text' | 'structured';
  changed: boolean;
  diff?: string;
  changedKeys?: string[];
  truncated: boolean;
}

export interface VerificationPayload {
  status: VerificationStatus;
  verification: PadVerification | null;
  diff: VerificationDiff | null;
}

interface VerificationWire {
  status?: string;
  verified_by_name?: string | null;
  verified_at?: string | null;
  expires_at?: string | null;
  stale_at?: string | null;
  verified_version_id?: string | null;
}

/** Wire summary object -> client shape; null/absent = never verified. */
export function verificationFromWire(
  wire: VerificationWire | null | undefined,
): PadVerification | undefined {
  if (!wire || !wire.status || wire.status === 'unverified') return undefined;
  return {
    status: wire.status as PadVerification['status'],
    ...(wire.verified_by_name ? { verifiedByName: wire.verified_by_name } : {}),
    ...(wire.verified_at ? { verifiedAt: wire.verified_at } : {}),
    ...(wire.expires_at ? { expiresAt: wire.expires_at } : {}),
    ...(wire.stale_at ? { staleAt: wire.stale_at } : {}),
    ...(wire.verified_version_id
      ? { verifiedVersionId: wire.verified_version_id } : {}),
  };
}

function payloadFromWire(body: {
  status?: string;
  verification?: VerificationWire | null;
  diff?: {
    kind?: string; changed?: boolean; diff?: string;
    changed_keys?: string[]; truncated?: boolean;
  } | null;
}): VerificationPayload {
  return {
    status: (body.status as VerificationStatus) || 'unverified',
    verification: verificationFromWire(body.verification) ?? null,
    diff: body.diff
      ? {
          kind: body.diff.kind === 'structured' ? 'structured' : 'text',
          changed: Boolean(body.diff.changed),
          ...(body.diff.diff ? { diff: body.diff.diff } : {}),
          ...(body.diff.changed_keys
            ? { changedKeys: body.diff.changed_keys } : {}),
          truncated: Boolean(body.diff.truncated),
        }
      : null,
  };
}

async function request(
  padId: string, init?: RequestInit,
): Promise<VerificationPayload> {
  const response = await apiFetch(`/api/pad/${padId}/verification`, init);
  if (!response.ok) throw new Error(`verification ${response.status}`);
  return payloadFromWire(await response.json());
}

export function fetchVerification(padId: string): Promise<VerificationPayload> {
  return request(padId);
}

/** Verify now; expiresInDays null = no expiry. */
export function verifyPad(
  padId: string, expiresInDays: number | null,
): Promise<VerificationPayload> {
  return request(padId, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(
      expiresInDays === null ? {} : { expires_in_days: expiresInDays },
    ),
  });
}

export function clearVerification(padId: string): Promise<VerificationPayload> {
  return request(padId, { method: 'DELETE' });
}
