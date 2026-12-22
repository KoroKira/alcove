import React from 'react';
import { useTranslation } from 'react-i18next';
import { FolderOpen, GraduationCap, Home, PenLine, Plus, Search } from 'lucide-react';
import type { NavDestination } from './PadSidebar';
import { beginCreationFlow, recordCreation } from '../lib/creationFunnel';
import './MobileBottomNav.scss';

/**
 * Thumb-first phone navigation (issue #117).
 *
 * On phone widths the collapsed 52px icon rail stole permanent width and
 * put every destination at the top of the screen, out of thumb reach.
 * This bar replaces it under 768px (the rail stays on desktop): six
 * labelled targets in the bottom thumb zone, each at least 44px tall
 * and 60px wide at 360px, safe-area aware. The labelled pencil opens a
 * blank drawing page in one tap (issue #348) — the "+" still opens the
 * full add modal, and a long-press-only shortcut was rejected as
 * undiscoverable. Secondary destinations (assistant, graph, favorites,
 * trash, appearance) stay in the file drawer opened by "Files".
 */
interface MobileBottomNavProps {
  active: NavDestination;
  /** Flashcards due today, shown as a badge on Reviews. */
  reviewBadge?: number;
  onHome: () => void;
  onSearch: () => void;
  onAdd: () => void;
  /** One-tap blank drawing page (issue #348), pencil ready. */
  onDraw: () => void;
  drawDisabled?: boolean;
  onReview: () => void;
  onFiles: () => void;
}

const MobileBottomNav: React.FC<MobileBottomNavProps> = ({
  active,
  reviewBadge = 0,
  onHome,
  onSearch,
  onAdd,
  onDraw,
  drawDisabled = false,
  onReview,
  onFiles,
}) => {
  const { t } = useTranslation();

  const item = (
    id: Exclude<NavDestination, null> | 'files',
    label: string,
    icon: React.ReactNode,
    onClick: () => void,
    badge = 0,
  ) => (
    <button
      key={id}
      type="button"
      className={`mobile-bottom-nav__item${active === id ? ' mobile-bottom-nav__item--active' : ''}`}
      onClick={onClick}
      aria-current={active === id ? 'page' : undefined}
      data-focus-return={id === 'home' ? 'home' : undefined}
    >
      <span className="mobile-bottom-nav__icon">
        {icon}
        {badge > 0 && (
          <span className="mobile-bottom-nav__badge">{badge > 99 ? '99+' : badge}</span>
        )}
      </span>
      <span className="mobile-bottom-nav__label">{label}</span>
    </button>
  );

  return (
    <nav className="mobile-bottom-nav" aria-label={t('nav.main')}>
      {item('home', t('nav.home'), <Home size={21} />, onHome)}
      {item('search', t('nav.searchShort'), <Search size={21} />, onSearch)}
      <button
        type="button"
        className="mobile-bottom-nav__add"
        onClick={() => { beginCreationFlow('mobile'); onAdd(); }}
        aria-label={t('nav.add')}
        data-focus-return="add"
      >
        <span className="mobile-bottom-nav__add-mark"><Plus size={22} /></span>
        <span className="mobile-bottom-nav__label">{t('dashboard.add')}</span>
      </button>
      <button
        type="button"
        className="mobile-bottom-nav__item mobile-bottom-nav__draw"
        onClick={() => { recordCreation('mobile', 'drawing'); onDraw(); }}
        disabled={drawDisabled}
        aria-label={t('create.blankDrawing')}
      >
        <span className="mobile-bottom-nav__icon"><PenLine size={21} /></span>
        <span className="mobile-bottom-nav__label">{t('nav.drawShort')}</span>
      </button>
      {item('review', t('nav.review'), <GraduationCap size={21} />, onReview, reviewBadge)}
      {item('files', t('sidebar.files'), <FolderOpen size={21} />, onFiles)}
    </nav>
  );
};

export default MobileBottomNav;
