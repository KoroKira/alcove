/**
 * Dated verification badge (#465): matte violet chip, no gradient,
 * no pill radius (mobile guardrail). Verified = filled tint,
 * expired = dashed outline, needs_review = stronger tint. The
 * label always carries the date so colour is never the only signal.
 */
import React from 'react';
import { useTranslation } from 'react-i18next';
import { AlertCircle, CheckCircle2, Clock } from 'lucide-react';
import type { PadVerification } from '../lib/padVerification';
import './VerificationBadge.scss';

const ICONS = {
  verified: CheckCircle2,
  expired: Clock,
  needs_review: AlertCircle,
} as const;

export function verificationDateLabel(
  verification: PadVerification, language: string,
): string {
  const raw = verification.status === 'expired'
    ? verification.expiresAt
    : verification.status === 'needs_review'
      ? verification.staleAt ?? verification.verifiedAt
      : verification.verifiedAt;
  if (!raw) return '';
  const date = new Date(raw);
  return Number.isNaN(date.getTime())
    ? ''
    : date.toLocaleDateString(language, {
        day: 'numeric', month: 'short', year: 'numeric',
      });
}

const VerificationBadge: React.FC<{
  verification: PadVerification;
  className?: string;
}> = ({ verification, className = '' }) => {
  const { t, i18n } = useTranslation();
  const Icon = ICONS[verification.status];
  const date = verificationDateLabel(verification, i18n.language);
  const label = t(`verification.status.${verification.status}`);
  const title = [
    verification.verifiedByName
      ? t('verification.by', { name: verification.verifiedByName })
      : '',
    verification.expiresAt
      ? t('verification.expiresOn', {
          date: new Date(verification.expiresAt).toLocaleDateString(
            i18n.language, { day: 'numeric', month: 'short', year: 'numeric' },
          ),
        })
      : '',
  ].filter(Boolean).join(' · ');
  return (
    <span
      className={`verification-badge verification-badge--${verification.status} ${className}`}
      title={title || label}
    >
      <Icon size={12} aria-hidden="true" />
      <span>{date ? `${label} · ${date}` : label}</span>
    </span>
  );
};

export default VerificationBadge;
