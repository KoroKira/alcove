import React, { useCallback, useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api, apiFetch } from '../api/client';
import { Select } from './primitives';
import './AgentJournal.scss';

/**
 * Agent journal (#261): what each MCP key / API token did, per key,
 * with filters and JSON/CSV export. Entries never carry tool arguments,
 * pad content or secrets (backend whitelist); the diff link opens the
 * pad history at the pre-edit snapshot when one exists.
 */

interface JournalKey {
  kind: 'mcp' | 'api';
  id: string;
  name: string;
  revoked: boolean;
}

interface JournalEntry {
  id: string;
  at: string | null;
  key_kind: string | null;
  key_id: string | null;
  key_name: string | null;
  tool: string;
  result: string;
  pad_id: string | null;
  pad_title: string | null;
  diff_url: string | null;
  error_code: string | null;
  // #275 delegation mandate link, when the entry is one.
  parent_key_id?: string | null;
  delegate_key_id?: string | null;
  delegation_depth?: number | null;
  delegate_scopes?: string | null;
  revoked_via?: string | null;
  cascade_count?: number | null;
  event_hash: string | null;
}

interface JournalResponse {
  entries?: JournalEntry[];
  keys?: JournalKey[];
}

const PERIODS = [
  { value: '', labelKey: 'agentJournal.periodAll', days: 0 },
  { value: '1', labelKey: 'agentJournal.periodDay', days: 1 },
  { value: '7', labelKey: 'agentJournal.periodWeek', days: 7 },
  { value: '30', labelKey: 'agentJournal.periodMonth', days: 30 },
];

export default function AgentJournal() {
  const { t, i18n } = useTranslation();
  const id = useId();
  const [entries, setEntries] = useState<JournalEntry[]>([]);
  const [keys, setKeys] = useState<JournalKey[]>([]);
  const [keyFilter, setKeyFilter] = useState('');
  const [resultFilter, setResultFilter] = useState('');
  const [period, setPeriod] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [exporting, setExporting] = useState(false);

  const query = useCallback(() => {
    const params = new URLSearchParams();
    if (keyFilter) {
      const [kind, ...rest] = keyFilter.split(':');
      params.set('key_kind', kind ?? '');
      params.set('key_id', rest.join(':'));
    }
    if (resultFilter) params.set('result', resultFilter);
    const days = PERIODS.find(entry => entry.value === period)?.days ?? 0;
    if (days > 0) {
      params.set('since', new Date(Date.now() - days * 86400000).toISOString());
    }
    return params.toString();
  }, [keyFilter, resultFilter, period]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    const suffix = query();
    api.get<JournalResponse>(`/api/agent-journal${suffix ? `?${suffix}` : ''}`, {
      signal: controller.signal,
    }).then(result => {
      if (controller.signal.aborted) return;
      setEntries(Array.isArray(result.entries) ? result.entries : []);
      if (Array.isArray(result.keys) && result.keys.length > 0) setKeys(result.keys);
    }).catch(cause => {
      if (!controller.signal.aborted) {
        setError(cause instanceof Error && cause.message
          ? cause.message : t('agentJournal.loadFailed'));
      }
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
    // t is stable enough; filters drive reloads.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query]);

  const exportJournal = async (format: 'json' | 'csv') => {
    if (exporting) return;
    setExporting(true);
    setError('');
    try {
      const suffix = query();
      const response = await apiFetch(
        `/api/agent-journal/export?format=${format}${suffix ? `&${suffix}` : ''}`,
      );
      if (!response.ok) throw new Error(t('agentJournal.exportFailed'));
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `alcove-agent-journal.${format}`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (cause) {
      setError(cause instanceof Error && cause.message
        ? cause.message : t('agentJournal.exportFailed'));
    } finally {
      setExporting(false);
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
    const current = target.closest<HTMLElement>('.agent-journal__entry');
    if (!current) return;
    const rows = Array.from(
      event.currentTarget.querySelectorAll<HTMLElement>('.agent-journal__entry'),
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

  const resultLabel = (result: string) => {
    if (result === 'success') return t('agentJournal.resultSuccess');
    if (result === 'denied') return t('agentJournal.resultDenied');
    return t('agentJournal.resultError');
  };

  return (
    <section className="agent-journal" aria-labelledby={`${id}-title`}>
      <h3 id={`${id}-title`}>{t('agentJournal.title')}</h3>
      <p>{t('agentJournal.intro')}</p>
      <div className="agent-journal__filters">
        <Select
          id={`${id}-key`}
          label={t('agentJournal.keyLabel')}
          value={keyFilter}
          onChange={setKeyFilter}
          options={[
            { value: '', label: t('agentJournal.allKeys') },
            ...keys.map(key => ({
              value: `${key.kind}:${key.id}`,
              label: `${key.name}${key.revoked ? ` (${t('agentJournal.revoked')})` : ''}`,
            })),
          ]}
        />
        <Select
          id={`${id}-result`}
          label={t('agentJournal.resultLabel')}
          value={resultFilter}
          onChange={setResultFilter}
          options={[
            { value: '', label: t('agentJournal.allResults') },
            { value: 'success', label: t('agentJournal.resultSuccess') },
            { value: 'error', label: t('agentJournal.resultError') },
            { value: 'denied', label: t('agentJournal.resultDenied') },
          ]}
        />
        <Select
          id={`${id}-period`}
          label={t('agentJournal.periodLabel')}
          value={period}
          onChange={setPeriod}
          options={PERIODS.map(entry => ({ value: entry.value, label: t(entry.labelKey) }))}
        />
      </div>
      <div className="agent-journal__exports">
        <button type="button" disabled={exporting} onClick={() => void exportJournal('json')}>
          {t('agentJournal.exportJson')}
        </button>
        <button type="button" disabled={exporting} onClick={() => void exportJournal('csv')}>
          {t('agentJournal.exportCsv')}
        </button>
      </div>
      {loading ? (
        <p role="status">{t('agentJournal.loading')}</p>
      ) : error ? (
        <p role="alert">{error}</p>
      ) : entries.length === 0 ? (
        <p>{t('agentJournal.empty')}</p>
      ) : (
        <ul className="agent-journal__list" onKeyDown={onListKeyDown}>
          {entries.map(entry => (
            // tabIndex -1: reachable with the arrow keys above, no
            // extra Tab stop. Tab from a focused row reaches its link.
            <li key={entry.id} className="agent-journal__entry" tabIndex={-1}>
              <span className={`agent-journal__result agent-journal__result--${entry.result}`}>
                {resultLabel(entry.result)}
              </span>
              <strong>{entry.key_name ?? t('agentJournal.unknownKey')}</strong>
              <code>{entry.tool}</code>
              {entry.pad_id && (
                entry.diff_url
                  ? <a href={entry.diff_url}>{entry.pad_title ?? t('agentJournal.openPad')}</a>
                  : <span>{entry.pad_title ?? entry.pad_id}</span>
              )}
              {entry.at && (
                <time dateTime={entry.at}>
                  {new Date(entry.at).toLocaleString(i18n.language)}
                </time>
              )}
              {entry.error_code && <span>{entry.error_code}</span>}
              {entry.parent_key_id && (
                <span className="agent-journal__mandate">
                  {t('agentDelegation.delegatedFrom', {
                    name: entry.key_name ?? entry.parent_key_id,
                    depth: entry.delegation_depth ?? 1,
                  })}
                  {entry.delegate_scopes && <> · {entry.delegate_scopes}</>}
                  {entry.revoked_via && <> · {entry.revoked_via}</>}
                </span>
              )}
              {Boolean(entry.cascade_count) && (
                <span>{t('agentDelegation.delegatesCount', {
                  count: entry.cascade_count ?? 0,
                })}</span>
              )}
            </li>
          ))}
        </ul>
      )}
      <p className="agent-journal__hint">{t('agentJournal.chainHint')}</p>
    </section>
  );
}
