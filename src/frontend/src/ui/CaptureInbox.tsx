/**
 * Capture inbox (#501): one place for everything that came in through
 * the extension, the PWA share target or the capture API, with a
 * governed agent's folder/tags/duplicate/excerpt suggestion attached
 * when one was generated.
 *
 * Nothing here ever writes, merges or deletes on its own: a suggestion
 * only becomes real when "Apply selection" replays it through the same
 * proposal-approval path the Agent approvals queue uses. "Reject"/
 * "Dismiss" just remove the item from the inbox, they never touch the
 * pad. Every outcome (applied, rejected, dismissed, failed) is reported
 * per item, never as a single all-or-nothing result.
 *
 * The first page also carries a small, separately bounded list of
 * followed-source proposals (#506): non-duplicate feed entries, not
 * pads, shown with their provenance. "Capturer" is the one explicit
 * gesture that turns one into a pad (same endpoint the Sources digest
 * uses), so it can never be captured twice from either screen.
 */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X, Inbox as InboxIcon, Copy as DuplicateIcon, Power } from 'lucide-react';
import { api, ApiError } from '../api/client';
import './CaptureInbox.scss';

interface ProposalPreview {
  folder?: string | null;
  suggested_tags?: string[];
  duplicate?: { pad_id: string; title: string; reason: string; score: number | null } | null;
  excerpt?: string;
}

interface Proposal {
  id: string;
  status: 'pending' | 'approved' | 'rejected' | 'expired' | 'cancelled' | 'failed';
  preview: ProposalPreview;
  error: string | null;
}

interface InboxItem {
  pad_id: string;
  display_name: string;
  folder: string | null;
  tags: string[];
  source_url: string | null;
  source: string;
  thumbnail_url: string | null;
  created_at: string | null;
  proposal: Proposal | null;
}

interface SourceProposal {
  id: string;
  source_id: string;
  source_label: string | null;
  title: string;
  canonical_url: string | null;
  discovered_at: string | null;
}

interface InboxPage {
  items: InboxItem[];
  next_cursor: string | null;
  has_more: boolean;
  source_proposals?: SourceProposal[];
}

interface ResolveResult {
  pad_id: string;
  status: string;
  error?: string | null;
}

interface AgentStatus {
  enabled: boolean;
  revoked_at: string | null;
  usage: { daily_call_limit?: number | null; calls_today?: number };
}

interface Props {
  onClose: () => void;
}

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiError && err.message) return err.message;
  return fallback;
}

// Resolved items leave the inbox once applied/rejected/dismissed;
// "failed"/"error" stay so the owner notices and can retry (#501: never
// a silent all-or-nothing result).
const KEPT_STATUSES = new Set(['failed', 'error']);

export default function CaptureInbox({ onClose }: Props) {
  const { t, i18n } = useTranslation();
  const [items, setItems] = useState<InboxItem[] | null>(null);
  const [loadError, setLoadError] = useState('');
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState('');
  const [lastResults, setLastResults] = useState<Record<string, ResolveResult>>({});

  const [agent, setAgent] = useState<AgentStatus | null>(null);
  const [agentBusy, setAgentBusy] = useState(false);
  const [agentError, setAgentError] = useState('');

  const [sourceProposals, setSourceProposals] = useState<SourceProposal[]>([]);
  const [captureBusyId, setCaptureBusyId] = useState<string | null>(null);
  const [captureMessage, setCaptureMessage] = useState('');

  useEffect(() => {
    setLoadError('');
    api.get<InboxPage>('/api/inbox?limit=20')
      .then(res => {
        setItems(res.items);
        setNextCursor(res.next_cursor);
        setHasMore(res.has_more);
        setSourceProposals(res.source_proposals ?? []);
      })
      .catch(err => { setItems(null); setLoadError(errorMessage(err, t('captureInbox.loadError'))); });
    // t is stable enough here; this loads once, on mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    api.get<AgentStatus>('/api/inbox/agent')
      .then(res => { setAgent(res); setAgentError(''); })
      .catch(err => setAgentError(errorMessage(err, t('captureInbox.errorGeneric'))));
  }, [t]);

  const loadMore = async () => {
    if (!nextCursor) return;
    setLoadingMore(true);
    try {
      const res = await api.get<InboxPage>(
        `/api/inbox?limit=20&cursor=${encodeURIComponent(nextCursor)}`,
      );
      setItems(prev => [...(prev ?? []), ...res.items]);
      setNextCursor(res.next_cursor);
      setHasMore(res.has_more);
    } catch (err) {
      setLoadError(errorMessage(err, t('captureInbox.loadError')));
    } finally {
      setLoadingMore(false);
    }
  };

  const toggleSelect = (padId: string) => {
    setSelected(prev => {
      const next = new Set(prev);
      if (next.has(padId)) next.delete(padId); else next.add(padId);
      return next;
    });
  };

  const selectAll = () => setSelected(new Set((items ?? []).map(i => i.pad_id)));
  const clearSelection = () => setSelected(new Set());

  const applyResults = (results: ResolveResult[]) => {
    const byId = new Map(results.map(r => [r.pad_id, r]));
    setLastResults(Object.fromEntries(results.map(r => [r.pad_id, r])));
    setItems(prev => (prev ?? []).filter(item => {
      const result = byId.get(item.pad_id);
      return !result || KEPT_STATUSES.has(result.status);
    }));
    setSelected(new Set());
  };

  const resolveSelected = async (action: 'approve' | 'reject') => {
    if (selected.size === 0) return;
    setBusy(true);
    setActionError('');
    try {
      const res = await api.post<{ results: ResolveResult[] }>('/api/inbox/resolve', {
        body: { pad_ids: Array.from(selected), action },
      });
      applyResults(res.results);
    } catch (err) {
      setActionError(errorMessage(err, t('captureInbox.errorGeneric')));
    } finally {
      setBusy(false);
    }
  };

  const dismissSelected = async () => {
    if (selected.size === 0) return;
    setBusy(true);
    setActionError('');
    try {
      const res = await api.post<{ results: ResolveResult[] }>('/api/inbox/dismiss', {
        body: { pad_ids: Array.from(selected) },
      });
      applyResults(res.results);
    } catch (err) {
      setActionError(errorMessage(err, t('captureInbox.errorGeneric')));
    } finally {
      setBusy(false);
    }
  };

  const toggleAgent = async () => {
    if (!agent) return;
    setAgentBusy(true);
    setAgentError('');
    try {
      const res = await api.post<AgentStatus>('/api/inbox/agent', {
        body: { enabled: !agent.enabled },
      });
      setAgent(res);
    } catch (err) {
      setAgentError(errorMessage(err, t('captureInbox.errorGeneric')));
    } finally {
      setAgentBusy(false);
    }
  };

  const captureProposal = async (proposal: SourceProposal) => {
    setCaptureBusyId(proposal.id);
    setCaptureMessage('');
    try {
      await api.post(`/api/sources/entries/${proposal.id}/capture`, { body: {} });
      setSourceProposals(prev => prev.filter(p => p.id !== proposal.id));
      setCaptureMessage(t('sourceFeeds.entryCaptured', { title: proposal.title }));
    } catch (err) {
      setCaptureMessage(errorMessage(err, t('sourceFeeds.entryCaptureFailed')));
    } finally {
      setCaptureBusyId(null);
    }
  };

  const sourceLabel = (source: string) =>
    source === 'capture' ? t('captureInbox.sourceCapture')
      : source === 'share-target' ? t('captureInbox.sourceShareTarget') : source;

  const resultText = (result: ResolveResult | undefined): string | null => {
    if (!result) return null;
    if (result.status === 'failed') return t('captureInbox.resultFailed', { error: result.error ?? '' });
    if (result.status === 'error') return t('captureInbox.resultError', { error: result.error ?? '' });
    return null;
  };

  const formatDate = (value: string | null) => value
    ? new Date(value).toLocaleString(i18n.language, {
      day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
    })
    : '';

  const usage = agent?.usage;

  return (
    <div className="capture-inbox-overlay" onClick={e => e.target === e.currentTarget && onClose()}>
      <div className="capture-inbox" role="dialog" aria-modal="true" aria-label={t('captureInbox.title')}>
        <div className="capture-inbox__header">
          <span className="capture-inbox__title"><InboxIcon size={15} aria-hidden="true" /> {t('captureInbox.title')}</span>
          <button className="capture-inbox__close" onClick={onClose} aria-label={t('common.close')}><X size={16} /></button>
        </div>
        <p className="capture-inbox__subtitle">{t('captureInbox.subtitle')}</p>

        <div className="capture-inbox__agent">
          {agentError && <p className="capture-inbox__error">{agentError}</p>}
          {agent && (
            <>
              <span className={`capture-inbox__agent-status${agent.enabled ? '' : ' is-off'}`}>
                <Power size={13} aria-hidden="true" />
                {agent.enabled ? t('captureInbox.agentOn') : t('captureInbox.agentOff')}
              </span>
              {usage && typeof usage.calls_today === 'number' && (
                <span className="capture-inbox__agent-usage">
                  {t('captureInbox.usageToday', {
                    count: usage.calls_today, limit: usage.daily_call_limit ?? '—',
                  })}
                </span>
              )}
              <button className="capture-inbox__agent-toggle" onClick={() => void toggleAgent()} disabled={agentBusy}>
                {agent.enabled ? t('captureInbox.agentTurnOff') : t('captureInbox.agentTurnOn')}
              </button>
            </>
          )}
        </div>

        {sourceProposals.length > 0 && (
          <div className="capture-inbox__source-proposals">
            <p className="capture-inbox__source-proposals-title">{t('captureInbox.sourceProposalsTitle')}</p>
            {captureMessage && <p className="capture-inbox__result">{captureMessage}</p>}
            <ul className="capture-inbox__list">
              {sourceProposals.map(proposal => (
                <li key={proposal.id} className="capture-inbox__item capture-inbox__item--proposal">
                  <div className="capture-inbox__item-body">
                    <div className="capture-inbox__item-head">
                      <strong>{proposal.title}</strong>
                      {proposal.source_label && (
                        <span className="capture-inbox__source">
                          {t('captureInbox.sourceProposalFrom', { source: proposal.source_label })}
                        </span>
                      )}
                      {proposal.discovered_at && (
                        <span className="capture-inbox__date">{formatDate(proposal.discovered_at)}</span>
                      )}
                    </div>
                    <div className="capture-inbox__source-proposal-actions">
                      {proposal.canonical_url && (
                        <a href={proposal.canonical_url} target="_blank" rel="noreferrer">
                          {t('sourceFeeds.entryOpen')}
                        </a>
                      )}
                      <button
                        onClick={() => void captureProposal(proposal)}
                        disabled={captureBusyId === proposal.id}
                      >
                        {captureBusyId === proposal.id
                          ? t('sourceFeeds.entryCaptureBusy') : t('sourceFeeds.entryCapture')}
                      </button>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        )}

        {loadError && <p className="capture-inbox__error">{loadError}</p>}
        {!items && !loadError && <p className="capture-inbox__empty">{t('captureInbox.loading')}</p>}
        {items && items.length === 0 && (
          <p className="capture-inbox__empty">{t('captureInbox.emptyDescription')}</p>
        )}

        {items && items.length > 0 && (
          <>
            <div className="capture-inbox__toolbar">
              <span className="capture-inbox__selected-count">
                {t('captureInbox.selectedCount', { count: selected.size })}
              </span>
              <button onClick={selectAll} disabled={busy}>{t('captureInbox.selectAll')}</button>
              <button onClick={clearSelection} disabled={busy || selected.size === 0}>
                {t('captureInbox.clearSelection')}
              </button>
              <button
                className="capture-inbox__apply"
                onClick={() => void resolveSelected('approve')}
                disabled={busy || selected.size === 0}
              >
                {t('captureInbox.approveSelected')}
              </button>
              <button onClick={() => void resolveSelected('reject')} disabled={busy || selected.size === 0}>
                {t('captureInbox.rejectSelected')}
              </button>
              <button onClick={() => void dismissSelected()} disabled={busy || selected.size === 0}>
                {t('captureInbox.dismissSelected')}
              </button>
            </div>
            {actionError && <p className="capture-inbox__error">{actionError}</p>}

            <ul className="capture-inbox__list">
              {items.map(item => {
                const proposal = item.proposal;
                const preview = proposal?.preview;
                const result = resultText(lastResults[item.pad_id]);
                return (
                  <li key={item.pad_id} className="capture-inbox__item">
                    <label className="capture-inbox__select">
                      <input
                        type="checkbox"
                        checked={selected.has(item.pad_id)}
                        onChange={() => toggleSelect(item.pad_id)}
                        aria-label={t('captureInbox.selectItem', { title: item.display_name })}
                      />
                    </label>
                    <div className="capture-inbox__item-body">
                      <div className="capture-inbox__item-head">
                        <strong>{item.display_name}</strong>
                        <span className="capture-inbox__source">{sourceLabel(item.source)}</span>
                        {item.created_at && <span className="capture-inbox__date">{formatDate(item.created_at)}</span>}
                      </div>
                      {!proposal && <p className="capture-inbox__no-proposal">{t('captureInbox.noProposal')}</p>}
                      {proposal?.status === 'failed' && (
                        <p className="capture-inbox__failed">{t('captureInbox.previousAttemptFailed')}</p>
                      )}
                      {preview?.folder && (
                        <p className="capture-inbox__suggestion">
                          {t('captureInbox.folderSuggestion', { folder: preview.folder })}
                        </p>
                      )}
                      {preview?.suggested_tags && preview.suggested_tags.length > 0 && (
                        <p className="capture-inbox__suggestion">
                          {t('captureInbox.tagsSuggestion')}{' '}
                          {preview.suggested_tags.map(tag => (
                            <span key={tag} className="capture-inbox__tag">#{tag}</span>
                          ))}
                        </p>
                      )}
                      {preview?.duplicate && (
                        <p className="capture-inbox__duplicate">
                          <DuplicateIcon size={12} aria-hidden="true" />
                          {t('captureInbox.duplicateFlag', {
                            title: preview.duplicate.title,
                            reason: t(`captureInbox.duplicateReason.${preview.duplicate.reason}`),
                          })}
                        </p>
                      )}
                      {preview?.excerpt && <p className="capture-inbox__excerpt">{preview.excerpt}</p>}
                      {result && <p className="capture-inbox__result">{result}</p>}
                    </div>
                  </li>
                );
              })}
            </ul>
            {hasMore && (
              <button className="capture-inbox__load-more" onClick={() => void loadMore()} disabled={loadingMore}>
                {t('captureInbox.loadMore')}
              </button>
            )}
          </>
        )}
      </div>
    </div>
  );
}
