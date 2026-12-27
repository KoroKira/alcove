import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FolderOpen, Share2 } from 'lucide-react';
import { usePadShareRight } from '../hooks/usePadShareRight';
import ShareDialog from './ShareDialog';
import './MobilePadTitle.scss';

/**
 * Open-pad title bar, phone only (issue #117).
 *
 * On desktop the sidebar file list shows which pad is open. On a phone
 * the sidebar is a closed drawer, so a document/kanban/gantt/database/
 * latex pad opened from the dashboard showed no title at all — after
 * switching pads or coming back to the app there was no way to tell
 * which pad was on screen without opening the drawer. This slim bar
 * names the open pad (truncated, full title in the accessible name)
 * and tapping it opens the file drawer to switch pads. Matte surface,
 * violet arch mark only; type labels reuse the dashboard keys.
 * Canvas keeps its Excalidraw toolbar instead.
 *
 * Share (iPhone feedback 2026-12-27): sharing a pad on a phone was only
 * reachable through the drawer's long-press context menu. The bar now
 * carries a labelled "Share" button for owners/admins, resolved like
 * the context menu: owner synchronously, others through my-role;
 * disabled while loading, disabled with an "unavailable" mention when
 * my-role fails (fail-closed), absent for a confirmed non-admin role.
 */
interface MobilePadTitleProps {
  title: string;
  padType: string;
  onOpenFiles: () => void;
  /** Open pad: enables the Share button (omitted = no Share button). */
  padId?: string;
  ownerId?: string;
  currentUserId?: string;
}

const TYPE_LABEL_KEYS: Record<string, string> = {
  document: 'dashboard.typeDocument',
  kanban: 'dashboard.typeKanban',
  gantt: 'dashboard.typeGantt',
  latex: 'dashboard.typeLatex',
  database: 'dashboard.typeDatabase',
  canvas: 'dashboard.typeCanvas',
};

const MobilePadShare: React.FC<{ padId: string; padName: string; ownerId?: string | undefined; currentUserId?: string | undefined }> = ({
  padId, padName, ownerId, currentUserId,
}) => {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const right = usePadShareRight({ padId, currentUserId, ownerId });
  if (right === 'denied') return null;
  const allowed = right === 'allowed';
  const unavailable = right === 'error';
  const hintId = `mobile-pad-share-hint-${padId}`;
  return (
    <>
      <button
        type="button"
        className="mobile-pad-title__share"
        disabled={!allowed}
        aria-busy={right === 'loading' || undefined}
        {...(unavailable ? { 'aria-describedby': hintId } : {})}
        onClick={() => { if (allowed) setOpen(true); }}
      >
        <Share2 size={16} aria-hidden="true" />
        <span>{t('contextMenu.share')}</span>
      </button>
      {unavailable && (
        <span id={hintId} className="mobile-pad-title__share-hint">
          {t('contextMenu.shareUnavailable')}
        </span>
      )}
      {open && allowed && (
        <ShareDialog
          open
          onClose={() => setOpen(false)}
          target={{ kind: 'pad', padId, padName }}
        />
      )}
    </>
  );
};

const MobilePadTitle: React.FC<MobilePadTitleProps> = ({
  title, padType, onOpenFiles, padId, ownerId, currentUserId,
}) => {
  const { t } = useTranslation();
  const typeKey = TYPE_LABEL_KEYS[padType];
  return (
    <div className="mobile-pad-title">
      <button
        type="button"
        className="mobile-pad-title__files"
        onClick={onOpenFiles}
        aria-label={`${title} — ${t('sidebar.files')}`}
        title={title}
      >
        <span className="mobile-pad-title__mark" aria-hidden="true" />
        <span className="mobile-pad-title__name">{title}</span>
        {typeKey && <span className="mobile-pad-title__type">{t(typeKey)}</span>}
        <FolderOpen size={17} aria-hidden="true" className="mobile-pad-title__icon" />
      </button>
      {padId && (
        // Keyed by pad: a pad switch never keeps the previous dialog open.
        <MobilePadShare key={padId} padId={padId} padName={title} ownerId={ownerId} currentUserId={currentUserId} />
      )}
    </div>
  );
};

export default MobilePadTitle;
