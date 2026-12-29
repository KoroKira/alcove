/**
 * Cited summary panel (#489): matte violet floating panel, mirrors
 * CommentsPanel's layout. Generation itself runs entirely client-side
 * (local Ollama only, through the existing same-origin proxy -- see
 * lib/citedSummary.ts); this component only drives that call and
 * renders the result the backend already verified. No bullet shown
 * here is ever uncited: a bullet with zero valid citations is dropped
 * server-side before it reaches this component (services/cited_summary.py).
 */
import React, { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDown, FileText, History, Quote, X } from 'lucide-react';
import { pickChatModel, useOllamaModels } from '../hooks/useOllama';
import {
  fetchCitedSummarySource, generateCitedSummaryDraft, getCitedSummary,
  postCitedSummaryDraft, type CitedBullet, type CitedCitation, type CitedSummaryVersion,
} from '../lib/citedSummary';
import { Button, EmptyState, IconButton } from './primitives';
import './CitedSummaryPanel.scss';

const SAVED_MODEL_KEY = 'pad-ws-ai-model';

interface Props {
  padId: string;
  docContext: string;
  onClose: () => void;
  onLocateCitation?: (citation: CitedCitation) => void;
}

function BulletList({
  bullets, onLocateCitation,
}: { bullets: CitedBullet[]; onLocateCitation?: ((c: CitedCitation) => void) | undefined }) {
  const { t } = useTranslation();
  return (
    <ul className="cited-summary-panel__bullets">
      {bullets.map((bullet, i) => (
        <li key={i} className="cited-summary-panel__bullet">
          <p className="cited-summary-panel__bullet-text">{bullet.text}</p>
          <div className="cited-summary-panel__citations">
            {bullet.citations.map((citation, j) => (
              <button
                key={j}
                type="button"
                className="cited-summary-panel__citation"
                title={citation.quote}
                onClick={() => onLocateCitation?.(citation)}
              >
                <Quote size={11} aria-hidden="true" />
                <span className="cited-summary-panel__citation-quote">{citation.quote}</span>
                <span className="cited-summary-panel__citation-open">{t('citedSummary.openPassage')}</span>
              </button>
            ))}
          </div>
        </li>
      ))}
    </ul>
  );
}

const CitedSummaryPanel: React.FC<Props> = ({ padId, docContext, onClose, onLocateCitation }) => {
  const { t, i18n } = useTranslation();
  const lang = i18n.language.startsWith('fr') ? 'fr' : 'en';
  const { available, chatModelNames, defaultModel } = useOllamaModels();

  const [latest, setLatest] = useState<CitedSummaryVersion | null>(null);
  const [history, setHistory] = useState<CitedSummaryVersion[]>([]);
  const [showHistory, setShowHistory] = useState(false);
  const [showDetailed, setShowDetailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let cancelled = false;
    getCitedSummary(padId)
      .then(({ latest: l, history: h }) => {
        if (cancelled) return;
        setLatest(l);
        setHistory(h);
        setLoaded(true);
      })
      .catch(() => { if (!cancelled) setLoaded(true); });
    return () => { cancelled = true; };
  }, [padId]);

  const hasContent = docContext.trim().length > 0;

  const generate = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      const model = pickChatModel(chatModelNames, localStorage.getItem(SAVED_MODEL_KEY) ?? defaultModel)
        ?? defaultModel;
      let source = docContext;
      try {
        source = await fetchCitedSummarySource(padId);
      } catch {
        // Fall back to the locally-held content; the backend is the
        // authority on the final citations either way.
      }
      const draft = await generateCitedSummaryDraft(model, source, lang);
      if (draft.bullets.length === 0) {
        setError(t('citedSummary.insufficient'));
        return;
      }
      const saved = await postCitedSummaryDraft(padId, draft);
      setLatest(saved);
      setHistory(h => [saved, ...h].slice(0, 20));
      if (saved.status === 'insufficient') setError(t('citedSummary.insufficient'));
    } catch (err) {
      setError(err instanceof Error ? err.message : t('citedSummary.ollamaUnavailable'));
    } finally {
      setBusy(false);
    }
  }, [chatModelNames, defaultModel, docContext, lang, padId, t]);

  const formatDate = (raw: string | null) => (raw
    ? new Date(raw).toLocaleString(i18n.language, {
        day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
      })
    : '');

  return (
    <div className="cited-summary-panel">
      <div className="cited-summary-panel__header">
        <h2>
          <FileText size={15} aria-hidden="true" />
          {t('citedSummary.title')}
        </h2>
        <IconButton label={t('citedSummary.close')} size="sm" onClick={onClose}>
          <X size={16} />
        </IconButton>
      </div>
      <div className="cited-summary-panel__scroll">
        <p className="cited-summary-panel__subtitle">{t('citedSummary.subtitle')}</p>

        {!hasContent && (
          <p className="cited-summary-panel__notice">{t('citedSummary.noContent')}</p>
        )}
        {available === false && (
          <p className="cited-summary-panel__notice" role="alert">{t('citedSummary.ollamaUnavailable')}</p>
        )}
        {error && (
          <p className="cited-summary-panel__notice" role="alert">{error}</p>
        )}

        <Button
          variant="primary"
          size="sm"
          loading={busy}
          disabled={!hasContent || available === false}
          onClick={generate}
        >
          {busy ? t('citedSummary.generating') : (latest ? t('citedSummary.regenerate') : t('citedSummary.generate'))}
        </Button>

        {latest && latest.status === 'ok' && (
          <div className="cited-summary-panel__result">
            <div className="cited-summary-panel__meta">
              <span>{t('citedSummary.modelLabel', { model: latest.model })}</span>
              <span>{t('citedSummary.generatedAt', { date: formatDate(latest.created_at) })}</span>
              <span className="cited-summary-panel__coverage">
                {t('citedSummary.coverage', { cited: latest.coverage.cited, total: latest.coverage.total })}
              </span>
            </div>
            {latest.rejected > 0 && (
              <p className="cited-summary-panel__rejected">
                {t('citedSummary.rejectedNotice', { count: latest.rejected })}
              </p>
            )}

            <h3 className="cited-summary-panel__section-title">{t('citedSummary.shortLabel')}</h3>
            <BulletList bullets={latest.short ?? []} onLocateCitation={onLocateCitation} />

            <button
              type="button"
              className="cited-summary-panel__toggle"
              onClick={() => setShowDetailed(v => !v)}
              aria-expanded={showDetailed}
            >
              <ChevronDown size={13} className={showDetailed ? 'cited-summary-panel__chevron--open' : ''} aria-hidden="true" />
              {t('citedSummary.detailedLabel')}
            </button>
            {showDetailed && <BulletList bullets={latest.detailed ?? []} onLocateCitation={onLocateCitation} />}
          </div>
        )}

        {loaded && !latest && !busy && !error && (
          <EmptyState icon={<FileText size={22} />} title={t('citedSummary.emptyState')} />
        )}

        {history.length > 0 && (
          <div className="cited-summary-panel__history">
            <button
              type="button"
              className="cited-summary-panel__toggle"
              onClick={() => setShowHistory(v => !v)}
              aria-expanded={showHistory}
            >
              <History size={13} aria-hidden="true" />
              {t('citedSummary.historyLabel')}
            </button>
            {showHistory && (
              <ul className="cited-summary-panel__history-list">
                {history.map(entry => (
                  <li key={entry.version}>
                    <span>v{entry.version}</span>
                    <span>{formatDate(entry.created_at)}</span>
                    <span>{t('citedSummary.coverage', { cited: entry.coverage.cited, total: entry.coverage.total })}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </div>
  );
};

export default CitedSummaryPanel;
