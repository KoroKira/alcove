/**
 * Dated verification strip (#465) under the document toolbar:
 * status badge, who/when/until, the bounded diff against the
 * verified snapshot when content moved, and -- for editors only --
 * the verify gesture with a configurable expiry. Read-only readers
 * see the status and nothing actionable. Fresh server state on
 * mount and after every action; never the cached tab summary.
 */
import React, { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  clearVerification, fetchVerification, verifyPad,
  type VerificationPayload,
} from '../lib/padVerification';
import { notifyLibraryChanged } from '../lib/padLibrary';
import VerificationBadge from './VerificationBadge';
import { Button, Select } from './primitives';
import './VerificationPanel.scss';

const EXPIRY_OPTIONS = ['30', '90', '180', '365', 'none'] as const;

const VerificationPanel: React.FC<{
  padId: string;
  readOnly: boolean;
}> = ({ padId, readOnly }) => {
  const { t, i18n } = useTranslation();
  const [payload, setPayload] = useState<VerificationPayload | null>(null);
  const [expiry, setExpiry] = useState<string>('90');
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setPayload(null);
    setFailed(false);
    fetchVerification(padId)
      .then(result => { if (!cancelled) setPayload(result); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, [padId]);

  const act = useCallback(async (run: () => Promise<VerificationPayload>) => {
    setBusy(true);
    setFailed(false);
    try {
      setPayload(await run());
      notifyLibraryChanged();
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }, []);

  // Nothing honest to show yet, or the read failed: stay silent
  // rather than invent a status. Editors still get the gesture
  // once state lands.
  if (!payload) return null;
  const { verification, diff } = payload;
  if (!verification && readOnly) return null;

  const formatDate = (raw?: string) => (raw
    ? new Date(raw).toLocaleDateString(i18n.language, {
        day: 'numeric', month: 'short', year: 'numeric',
      })
    : '');

  return (
    <div className="verification-panel">
      <div className="verification-panel__row">
        {verification ? (
          <VerificationBadge verification={verification} />
        ) : (
          <span className="verification-panel__none">
            {t('verification.status.unverified')}
          </span>
        )}
        {verification?.verifiedByName && (
          <span className="verification-panel__meta">
            {t('verification.by', { name: verification.verifiedByName })}
            {verification.verifiedAt
              ? ` · ${formatDate(verification.verifiedAt)}` : ''}
          </span>
        )}
        {verification?.expiresAt && verification.status !== 'expired' && (
          <span className="verification-panel__meta">
            {t('verification.expiresOn', {
              date: formatDate(verification.expiresAt),
            })}
          </span>
        )}
        {!readOnly && (
          <span className="verification-panel__actions">
            <Select
              size="sm"
              value={expiry}
              onChange={setExpiry}
              aria-label={t('verification.expiryLabel')}
              options={EXPIRY_OPTIONS.map(value => ({
                value,
                label: value === 'none'
                  ? t('verification.expiryNone')
                  : t('verification.expiryDays', { count: Number(value) }),
              }))}
            />
            <Button
              variant="ghost"
              size="sm"
              disabled={busy}
              onClick={() => act(() => verifyPad(
                padId, expiry === 'none' ? null : Number(expiry),
              ))}
            >
              {verification
                ? t('verification.reverify')
                : t('verification.verify')}
            </Button>
            {verification && (
              <Button
                variant="ghost"
                size="sm"
                disabled={busy}
                onClick={() => act(() => clearVerification(padId))}
              >
                {t('verification.clear')}
              </Button>
            )}
          </span>
        )}
        {failed && (
          <span className="verification-panel__error" role="alert">
            {t('verification.failed')}
          </span>
        )}
      </div>
      {verification?.status === 'needs_review' && diff?.changed && (
        <details className="verification-panel__diff">
          <summary>{t('verification.diffSinceVerified')}</summary>
          {diff.kind === 'text' && diff.diff ? (
            <pre>{diff.diff}</pre>
          ) : (
            <p>{t('verification.changedKeys', {
              keys: (diff.changedKeys ?? []).join(', '),
            })}</p>
          )}
          {diff.truncated && <p>{t('verification.diffTruncated')}</p>}
        </details>
      )}
    </div>
  );
};

export default VerificationPanel;
