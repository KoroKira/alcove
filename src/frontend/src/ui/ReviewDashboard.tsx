/**
 * Review dashboard (chantier #20, Recall's `/spaced-repetition` UI). The
 * FSRS-5 engine + review session already exist in FlashcardStudio.tsx — this
 * is purely the "here's how you're doing" surface Recall wraps around the
 * same idea: due counts, a streak grid, accuracy stats, a 7-day activity
 * chart. Reads the persisted queue stats (#119, GET /api/review/stats);
 * lib/reviewActivity.ts localStorage is only a fallback when the API is
 * unreachable (offline / read-only demo).
 */
import React, { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X, GraduationCap, Flame } from 'lucide-react';
import { getDueCounts, getRecentActivity, getTotals, getStreak } from '../lib/reviewActivity';
import { fetchStats, type ReviewStats } from '../lib/reviewApi';
import './ReviewDashboard.scss';

interface Props {
  onClose: () => void;
  onStartReview: () => void;
}

const WEEKDAY_LABEL_KEYS = ['review.weekdayMon', 'review.weekdayTue', 'review.weekdayWed', 'review.weekdayThu', 'review.weekdayFri', 'review.weekdaySat', 'review.weekdaySun'];

export default function ReviewDashboard({ onClose, onStartReview }: Props) {
  const { t } = useTranslation();

  const localDue = useMemo(() => getDueCounts(), []);
  const localActivity = useMemo(() => getRecentActivity(7), []);
  const localTotals = useMemo(() => getTotals(), []);
  const localStreak = useMemo(() => getStreak(), []);
  const [server, setServer] = useState<ReviewStats | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchStats()
      .then(stats => { if (!cancelled && stats && typeof stats.total === 'number') setServer(stats); })
      .catch(() => { /* keep the localStorage fallback */ });
    return () => { cancelled = true; };
  }, []);

  const due = server
    ? { today: server.due.today, thisWeek: server.due.this_week, nextWeek: server.due.next_week }
    : localDue;
  const activity = server ? server.activity : localActivity;
  const totals = server
    ? { answered: server.answered, correct: server.correct }
    : localTotals;
  const streak = server ? server.streak : localStreak;
  const accuracy = totals.answered > 0 ? Math.round((totals.correct / totals.answered) * 100) : 0;
  const maxAnswered = Math.max(1, ...activity.map(a => a.answered));

  // Weekday labels for the streak grid, oldest→newest, matching JS's
  // getDay() (0=Sunday) remapped to a Monday-first week like Recall's own.
  const streakDays = activity.map(a => {
    const jsDay = new Date(a.day * 86_400_000).getDay();
    const mondayFirst = (jsDay + 6) % 7;
    return { ...a, label: t(WEEKDAY_LABEL_KEYS[mondayFirst]!) };
  });

  return (
    <div className="review-dashboard-overlay">
      <div className="review-dashboard">
        <div className="review-dashboard__header">
          <div className="review-dashboard__title">
            <GraduationCap size={16} /> {t('review.title')}
          </div>
          <button className="review-dashboard__close" onClick={onClose}><X size={16} /></button>
        </div>

        <div className="review-dashboard__hero">
          <div className="review-dashboard__hero-text">
            <div className="review-dashboard__hero-title">
              {t('review.heroTitle')}
            </div>
            <div className="review-dashboard__hero-sub">
              {t('review.heroSub')}
            </div>
          </div>
          <button className="review-dashboard__start" onClick={onStartReview}>
            {t('review.start')}
          </button>
        </div>

        <div className="review-dashboard__stats">
          <div className="review-dashboard__stat">
            <div className="review-dashboard__stat-icon"><GraduationCap size={14} /></div>
            <div className="review-dashboard__stat-label">{t('review.readyToday')}</div>
            <div className="review-dashboard__stat-value">{due.today}</div>
          </div>
          <div className="review-dashboard__stat">
            <div className="review-dashboard__stat-label">{t('review.dueThisWeek')}</div>
            <div className="review-dashboard__stat-value">{due.thisWeek}</div>
          </div>
          <div className="review-dashboard__stat">
            <div className="review-dashboard__stat-label">{t('review.dueNextWeek')}</div>
            <div className="review-dashboard__stat-value">{due.nextWeek}</div>
          </div>
        </div>

        <div className="review-dashboard__section">
          <div className="review-dashboard__section-title">
            {t('review.streakTitle')}
          </div>
          <div className="review-dashboard__streak">
            <div className="review-dashboard__streak-grid">
              {streakDays.map(d => (
                <div key={d.day} className="review-dashboard__streak-day">
                  <div className="review-dashboard__streak-label">{d.label}</div>
                  <div className={`review-dashboard__streak-dot${d.answered > 0 ? ' review-dashboard__streak-dot--active' : ''}`} />
                </div>
              ))}
            </div>
            <div className="review-dashboard__streak-count">
              <Flame size={14} className={streak > 0 ? 'review-dashboard__streak-flame--on' : ''} />
              {streak} {t(streak === 1 ? 'review.streakDay' : 'review.streakDays')}
            </div>
          </div>
        </div>

        <div className="review-dashboard__stats">
          <div className="review-dashboard__stat">
            <div className="review-dashboard__stat-label">{t('review.answered')}</div>
            <div className="review-dashboard__stat-value">{totals.answered}</div>
          </div>
          <div className="review-dashboard__stat">
            <div className="review-dashboard__stat-label">{t('review.correct')}</div>
            <div className="review-dashboard__stat-value">{totals.correct}</div>
          </div>
          <div className="review-dashboard__stat">
            <div className="review-dashboard__stat-label">{t('review.accuracy')}</div>
            <div className="review-dashboard__stat-value">{accuracy}%</div>
          </div>
        </div>

        <div className="review-dashboard__section">
          <div className="review-dashboard__section-title">
            {t('review.activityTitle')}
          </div>
          {totals.answered === 0 ? (
            <div className="review-dashboard__no-activity">
              {t('review.noActivity')}
            </div>
          ) : (
            <div className="review-dashboard__chart">
              {activity.map(a => (
                <div key={a.day} className="review-dashboard__chart-col" title={t('review.chartTitle', { answered: a.answered, correct: a.correct })}>
                  <div
                    className="review-dashboard__chart-bar"
                    style={{ height: `${Math.max(4, (a.answered / maxAnswered) * 100)}%` }}
                  />
                  <div className="review-dashboard__chart-val">{a.answered || ''}</div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
