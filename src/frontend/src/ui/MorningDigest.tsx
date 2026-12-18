/**
 * Morning digest on the Dashboard (resurfacing, Recall gap): cards
 * due today + dormant folders coming back up. An invitation, not a
 * debt: no streak, no red overdue counter, and the section simply
 * does not render when there is nothing due and nothing dormant.
 * Same payload as the MCP `daily_digest` tool.
 */
import React, { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Sunrise, FolderOpen, GraduationCap } from 'lucide-react';
import { fetchDigest, type DailyDigest } from '../lib/reviewApi';
import { Button } from './primitives';
import './MorningDigest.scss';

interface Props {
  onSelectPad: (padId: string) => void;
  onOpenFolder: (folder: string) => void;
  onStartReview?: () => void;
  /** Injectable for tests (vitest isolate:false leaks module mocks
   *  between files, so tests pass a loader instead of mocking). */
  loadDigest?: () => Promise<DailyDigest>;
}

const MorningDigest: React.FC<Props> = ({ onSelectPad, onOpenFolder, onStartReview, loadDigest = fetchDigest }) => {
  const { t } = useTranslation();
  const [digest, setDigest] = useState<DailyDigest | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const data = await loadDigest();
        if (!cancelled) setDigest(data);
      } catch {
        /* offline / demo: the digest is a bonus, never an error banner */
      }
    })();
    return () => { cancelled = true; };
  }, [loadDigest]);

  if (!digest) return null;
  const { review, dormant_folders: dormant, dormant_folder_count: dormantCount } = digest;
  if (review.due_today === 0 && dormant.length === 0) return null;

  const moreDormant = dormantCount - dormant.length;

  return (
    <section className="morning-digest" aria-label={t('digest.title')}>
      <div className="morning-digest__head">
        <span className="morning-digest__title">
          <Sunrise size={15} /> {t('digest.title')}
        </span>
        <small>{t('digest.subtitle')}</small>
        {/* #255 honesty: the digest is deterministic (due cards +
            dormant folders), no model writes it — say so instead of
            marking it as AI-generated. */}
        <small className="morning-digest__not-ai">{t('digest.notAi')}</small>
      </div>
      <div className="morning-digest__cols">
        {review.due_today > 0 && (
          <div className="morning-digest__block">
            <div className="morning-digest__due">
              <strong>{t('digest.dueToday', { count: review.due_today })}</strong>
              {review.due_this_week > 0 && (
                <span>{t('digest.dueThisWeek', { count: review.due_this_week })}</span>
              )}
              {onStartReview && (
                <Button size="sm" onClick={onStartReview}>
                  <GraduationCap size={14} /> {t('digest.reviewCta')}
                </Button>
              )}
            </div>
            <ul className="morning-digest__cards">
              {review.due_cards.slice(0, 3).map((card, i) => (
                <li key={i}>
                  {card.pad_id ? (
                    <button type="button" onClick={() => onSelectPad(card.pad_id!)}>
                      {card.question}
                    </button>
                  ) : (
                    <span>{card.question}</span>
                  )}
                  {card.pad_title && <small>{card.pad_title}</small>}
                </li>
              ))}
            </ul>
          </div>
        )}
        {dormant.length > 0 && (
          <div className="morning-digest__block">
            <div className="morning-digest__block-title">{t('digest.dormantTitle')}</div>
            <ul className="morning-digest__folders">
              {dormant.map(folder => (
                <li key={folder.folder}>
                  <button
                    type="button"
                    className="morning-digest__folder"
                    onClick={() => onOpenFolder(folder.folder)}
                    title={t('digest.openFolder', { folder: folder.folder })}
                  >
                    <FolderOpen size={14} />
                    <span className="morning-digest__folder-name">{folder.folder}</span>
                    <small>
                      {t('digest.padCount', { count: folder.pad_count })}
                      {' · '}
                      {t('digest.dormantDays', { count: folder.days_dormant })}
                    </small>
                  </button>
                  {folder.pads.length > 0 && (
                    <span className="morning-digest__folder-pads">
                      {folder.pads.map(pad => (
                        <button key={pad.pad_id} type="button" onClick={() => onSelectPad(pad.pad_id)}>
                          {pad.title}
                        </button>
                      ))}
                    </span>
                  )}
                </li>
              ))}
            </ul>
            {moreDormant > 0 && (
              <small className="morning-digest__more">
                {t('digest.moreDormant', { count: moreDormant })}
              </small>
            )}
          </div>
        )}
      </div>
    </section>
  );
};

export default MorningDigest;
