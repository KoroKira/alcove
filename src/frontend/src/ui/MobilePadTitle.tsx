import React from 'react';
import { useTranslation } from 'react-i18next';
import { FolderOpen } from 'lucide-react';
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
 * violet arch mark only; no new i18n keys (type labels reuse the
 * dashboard ones). Canvas keeps its Excalidraw toolbar instead.
 */
interface MobilePadTitleProps {
  title: string;
  padType: string;
  onOpenFiles: () => void;
}

const TYPE_LABEL_KEYS: Record<string, string> = {
  document: 'dashboard.typeDocument',
  kanban: 'dashboard.typeKanban',
  gantt: 'dashboard.typeGantt',
  latex: 'dashboard.typeLatex',
  database: 'dashboard.typeDatabase',
  canvas: 'dashboard.typeCanvas',
};

const MobilePadTitle: React.FC<MobilePadTitleProps> = ({ title, padType, onOpenFiles }) => {
  const { t } = useTranslation();
  const typeKey = TYPE_LABEL_KEYS[padType];
  return (
    <button
      type="button"
      className="mobile-pad-title"
      onClick={onOpenFiles}
      aria-label={`${title} — ${t('sidebar.files')}`}
      title={title}
    >
      <span className="mobile-pad-title__mark" aria-hidden="true" />
      <span className="mobile-pad-title__name">{title}</span>
      {typeKey && <span className="mobile-pad-title__type">{t(typeKey)}</span>}
      <FolderOpen size={17} aria-hidden="true" className="mobile-pad-title__icon" />
    </button>
  );
};

export default MobilePadTitle;
