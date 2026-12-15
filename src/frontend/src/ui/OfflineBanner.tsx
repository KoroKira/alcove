import React from 'react';
import { useTranslation } from 'react-i18next';
import { WifiOff } from 'lucide-react';
import './OfflineBanner.scss';

/**
 * Honest offline state (issue #53): cached pads stay readable, writes are
 * blocked until the network returns. Matte surface, single violet accent
 * border, no glow. `raised` lifts it above the read-only demo pill.
 */
export default function OfflineBanner({ raised = false }: { raised?: boolean }) {
  const { t } = useTranslation();
  return (
    <div
      className={`offline-banner${raised ? ' offline-banner--raised' : ''}`}
      role="status"
      aria-live="polite"
    >
      <WifiOff size={14} aria-hidden="true" className="offline-banner__icon" />
      <span>{t('offline')}</span>
    </div>
  );
}
