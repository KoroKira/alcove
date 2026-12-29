import React, { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api } from '../api/client';
import { Badge, Button, EmptyState, useConfirm, useToast } from './primitives';
import './AgentApprovals.scss';

/**
 * Human approval queue for agent writes (#260). Proposals come from
 * MCP keys / API tokens with proposal mode on: nothing was written
 * yet. Approving replays the stored call once; rejecting, expiry or
 * credential revocation never applies anything.
 */

export interface AgentProposal {
  id: string;
  source: 'mcp' | 'api_token' | 'capture_agent';
  credential_name: string;
  operation: string;
  status: 'pending' | 'approved' | 'rejected' | 'expired' | 'cancelled' | 'failed';
  preview: {
    title?: string;
    pad_name?: string;
    before?: string;
    after?: string;
    before_truncated?: boolean;
    after_truncated?: boolean;
    edit_count?: number;
  };
  created_at: string | null;
  expires_at: string | null;
  decided_at: string | null;
  result: { url?: string; id?: string } | null;
  error: string | null;
}

interface ProposalsResponse {
  proposals?: AgentProposal[];
  pending_count?: number;
}

const OPERATIONS = [
  'write_note', 'append_to_pad', 'edit_pad', 'organize_pad',
  'create_pad', 'update_pad_content', 'update_pad_metadata',
  'capture', 'capture_triage', 'obsidian_push',
] as const;

export default function AgentApprovals() {
  const { t, i18n } = useTranslation();
  const { toast } = useToast();
  const confirm = useConfirm();
  const id = useId();
  const [proposals, setProposals] = useState<AgentProposal[]>([]);
  const [pendingCount, setPendingCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [showHistory, setShowHistory] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  // Row to focus once a decision lands (#33): in pending view the row
  // leaves the list, so the next row takes its place (the previous
  // one when the last row goes); in history view the row stays but
  // loses its buttons, so focus the row itself. Either way the state
  // update unmounts the focused button, hence the pending ref + effect.
  const pendingFocusRef = useRef<number | null>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const reloadRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const pending = pendingFocusRef.current;
    if (pending === null || loading) return;
    pendingFocusRef.current = null;
    const rows = listRef.current?.querySelectorAll<HTMLElement>('.agent-approvals__item');
    if (rows && rows.length > 0) {
      rows[Math.min(pending, rows.length - 1)]?.focus();
    } else {
      // No proposal left: the empty state shows, keep focus in the
      // section instead of dropping it on body.
      reloadRef.current?.focus();
    }
  }, [proposals, loading]);

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setLoadError('');
    try {
      const data = await api.get<ProposalsResponse>(
        showHistory ? '/api/agent-approvals' : '/api/agent-approvals?status=pending',
        { signal },
      );
      if (signal?.aborted) return;
      setProposals(Array.isArray(data.proposals) ? data.proposals : []);
      setPendingCount(data.pending_count ?? 0);
    } catch (cause) {
      if (!signal?.aborted) {
        setLoadError(cause instanceof Error && cause.message
          ? cause.message : t('agentApprovals.loadFailed'));
      }
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
    // t is stable enough; reloads are driven by showHistory.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showHistory]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const decide = async (proposal: AgentProposal, action: 'approve' | 'reject') => {
    if (action === 'reject') {
      const confirmed = await confirm({
        title: t('agentApprovals.rejectTitle'),
        message: t('agentApprovals.rejectMessage'),
        confirmLabel: t('agentApprovals.reject'),
        danger: true,
      });
      if (!confirmed) return;
    }
    pendingFocusRef.current = Math.max(
      0, proposals.findIndex(row => row.id === proposal.id));
    setBusyId(proposal.id);
    try {
      const data = await api.post<{ proposal: AgentProposal }>(
        `/api/agent-approvals/${encodeURIComponent(proposal.id)}/${action}`,
      );
      const updated = data.proposal;
      setProposals(previous => showHistory
        ? previous.map(row => row.id === updated.id ? updated : row)
        : previous.filter(row => row.id !== updated.id));
      setPendingCount(previous => Math.max(0, previous - 1));
      toast({
        message: updated.status === 'failed'
          ? t('agentApprovals.failedMessage', { error: updated.error ?? '' })
          : t(action === 'approve'
            ? 'agentApprovals.approvedMessage'
            : 'agentApprovals.rejectedMessage'),
        tone: updated.status === 'failed' ? 'error' : 'success',
      });
    } catch (cause) {
      toast({
        message: cause instanceof Error && cause.message
          ? cause.message : t('agentApprovals.decideFailed'),
        tone: 'error',
      });
      void load();
    } finally {
      setBusyId(null);
    }
  };

  /* ── keyboard navigation between rows (#33) ──
     Every row was Tab-only and arrows were inert. Up/Down walk the
     rows, Home/End go to the ends, no wrap-around. Focus only:
     Enter/Space keep activating the focused control, Tab from a
     focused row reaches its actions. Arrows inside form fields and
     selects stay theirs. */
  const onListKeyDown = (event: React.KeyboardEvent<HTMLUListElement>) => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const target = event.target as HTMLElement;
    if (target.closest('.ap-select, input, textarea, select, [contenteditable="true"]')) return;
    const current = target.closest<HTMLElement>('.agent-approvals__item');
    if (!current) return;
    const rows = Array.from(
      event.currentTarget.querySelectorAll<HTMLElement>('.agent-approvals__item'),
    );
    const at = rows.indexOf(current);
    if (at < 0) return;
    const next = event.key === 'Home'
      ? rows[0]
      : event.key === 'End'
        ? rows.at(-1)
        : rows[at + (event.key === 'ArrowDown' ? 1 : -1)];
    event.preventDefault();
    next?.focus();
  };

  const formatDate = (value: string | null) => value
    ? new Date(value).toLocaleString(i18n.language, {
      day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
    })
    : '';

  const operationLabel = (operation: string) =>
    (OPERATIONS as readonly string[]).includes(operation)
      ? t(`agentApprovals.operation.${operation}`)
      : operation;

  const statusTone = (status: AgentProposal['status']) =>
    status === 'approved' ? 'success'
      : status === 'pending' ? 'accent'
        : status === 'failed' || status === 'rejected' ? 'danger' : 'warning';

  return (
    <section className="agent-approvals" aria-labelledby={`${id}-title`}>
      <h3 id={`${id}-title`} className="settings-dialog__section-title">
        {t('agentApprovals.title')}
        {pendingCount > 0 && (
          <span className="agent-approvals__count" aria-label={t('agentApprovals.pendingCount', { count: pendingCount })}>
            {pendingCount}
          </span>
        )}
      </h3>
      <p className="agent-approvals__intro">{t('agentApprovals.intro')}</p>
      <div className="agent-approvals__toolbar">
        <label className="agent-approvals__history">
          <input
            type="checkbox"
            checked={showHistory}
            onChange={event => setShowHistory(event.target.checked)}
          />
          {t('agentApprovals.showHistory')}
        </label>
        <Button ref={reloadRef} variant="ghost" size="sm" onClick={() => void load()}>
          {t('agentApprovals.reload')}
        </Button>
      </div>

      {loading ? (
        <p role="status">{t('agentApprovals.loading')}</p>
      ) : loadError ? (
        <div>
          <p role="alert">{loadError}</p>
          <Button variant="ghost" onClick={() => void load()}>
            {t('agentApprovals.reload')}
          </Button>
        </div>
      ) : proposals.length === 0 ? (
        <EmptyState
          title={t('agentApprovals.emptyTitle')}
          description={t('agentApprovals.emptyDescription')}
        />
      ) : (
        <ul ref={listRef} className="agent-approvals__list" onKeyDown={onListKeyDown}>
          {proposals.map(proposal => (
            // tabIndex -1: reachable with the arrow keys above, no
            // extra Tab stop. Tab from a focused row reaches its actions.
            <li key={proposal.id} className="agent-approvals__item" tabIndex={-1}>
              <div className="agent-approvals__head">
                <strong>{operationLabel(proposal.operation)}</strong>
                <Badge tone={statusTone(proposal.status)}>
                  {t(`agentApprovals.status.${proposal.status}`)}
                </Badge>
              </div>
              <p className="agent-approvals__meta">
                {t('agentApprovals.proposedBy', {
                  name: proposal.credential_name,
                  source: t(proposal.source === 'mcp'
                    ? 'agentApprovals.sourceMcp'
                    : proposal.source === 'capture_agent'
                      ? 'agentApprovals.sourceCaptureAgent' : 'agentApprovals.sourceApi'),
                })}
                {proposal.preview.pad_name && <> · {proposal.preview.pad_name}</>}
                {proposal.preview.title && <> · {proposal.preview.title}</>}
                {proposal.created_at && <> · {formatDate(proposal.created_at)}</>}
                {proposal.status === 'pending' && proposal.expires_at && (
                  <> · {t('agentApprovals.expiresOn', { date: formatDate(proposal.expires_at) })}</>
                )}
              </p>
              {proposal.preview.before && (
                <div className="agent-approvals__diff">
                  <span>{t('agentApprovals.before')}</span>
                  <pre>{proposal.preview.before}</pre>
                  {proposal.preview.before_truncated && <p>{t('agentApprovals.truncated')}</p>}
                </div>
              )}
              {proposal.preview.after && (
                <div className="agent-approvals__diff agent-approvals__diff--after">
                  <span>{t('agentApprovals.after')}</span>
                  <pre>{proposal.preview.after}</pre>
                  {proposal.preview.after_truncated && <p>{t('agentApprovals.truncated')}</p>}
                </div>
              )}
              {proposal.status === 'failed' && proposal.error && (
                <p role="alert">{t('agentApprovals.failedMessage', { error: proposal.error })}</p>
              )}
              {proposal.status === 'pending' && (
                <div className="agent-approvals__actions">
                  <Button
                    size="sm"
                    loading={busyId === proposal.id}
                    disabled={busyId !== null}
                    onClick={() => void decide(proposal, 'approve')}
                  >
                    {t('agentApprovals.approve')}
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={busyId !== null}
                    onClick={() => void decide(proposal, 'reject')}
                  >
                    {t('agentApprovals.reject')}
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
