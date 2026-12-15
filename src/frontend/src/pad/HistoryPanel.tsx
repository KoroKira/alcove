import React, { useEffect, useMemo, useRef, useState } from 'react';
import { X, RotateCcw, Clock } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { api, ApiError } from '../api/client';
import {
  collapseDiffRows,
  diffVersionData,
  versionText,
  type CanvasElementChange,
} from '../lib/versionDiff';
import './HistoryPanel.scss';

interface Version {
  id: string;
  pad_type: string;
  snapshot_reason: string;
  created_at: string;
}

interface VersionsResponse {
  versions?: Version[];
}

interface VersionPreviewResponse {
  data?: unknown;
}

interface Props {
  padId: string;
  onClose: () => void;
  onRestore: () => void | Promise<void>;
  canRestore?: boolean;
  restoreBlockedReason?: string;
  onRestoringChange?: (restoring: boolean) => void;
}

/** Rendered diff rows / canvas change entries are capped; counts stay exact. */
const MAX_DIFF_ROWS = 400;
const MAX_CANVAS_ENTRIES = 20;

const HistoryPanel: React.FC<Props> = ({
  padId,
  onClose,
  onRestore,
  canRestore = true,
  restoreBlockedReason,
  onRestoringChange,
}) => {
  const { t, i18n } = useTranslation();
  const [versions, setVersions] = useState<Version[]>([]);
  const [loading, setLoading] = useState(true);
  const [restoring, setRestoring] = useState<string | null>(null);
  const [confirmation, setConfirmation] = useState<Version | null>(null);
  const [selectedData, setSelectedData] = useState<unknown>(null);
  const [previousData, setPreviousData] = useState<unknown>(null);
  const [hasPrevious, setHasPrevious] = useState(false);
  const [diffUnavailable, setDiffUnavailable] = useState(false);
  const [view, setView] = useState<'diff' | 'preview'>('diff');
  const [previewId, setPreviewId] = useState<string | null>(null);
  const [previewLoadingId, setPreviewLoadingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const restoreTrigger = useRef<HTMLButtonElement | null>(null);
  const previewRequest = useRef<AbortController | null>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const dataCache = useRef(new Map<string, unknown>());

  useEffect(() => {
    const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeRef.current?.focus();
    return () => {
      previewRequest.current?.abort();
      if (trigger?.isConnected) trigger.focus();
    };
  }, []);

  useEffect(() => {
    if (confirmation) cancelRef.current?.focus();
  }, [confirmation]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    setVersions([]);
    setSelectedData(null);
    setPreviousData(null);
    setHasPrevious(false);
    setDiffUnavailable(false);
    setPreviewId(null);
    setPreviewLoadingId(null);
    setConfirmation(null);
    dataCache.current.clear();
    previewRequest.current?.abort();
    api.get<VersionsResponse>(`/api/pad/${padId}/versions`, { retries: 0 })
      .then(d => { if (active) setVersions(Array.isArray(d.versions) ? d.versions : []); })
      .catch(cause => {
        if (!active) return;
        setVersions([]);
        setError(cause instanceof ApiError && cause.status ? t('history.loadErrorStatus', { status: cause.status }) : t('history.loadError'));
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [padId]); // t omitted: a language switch must not reload the history

  const fetchVersionData = async (versionId: string, signal: AbortSignal): Promise<unknown> => {
    const cached = dataCache.current.get(versionId);
    if (cached !== undefined) return cached;
    const d = await api.get<VersionPreviewResponse>(`/api/pad/${padId}/versions/${versionId}`, { signal, retries: 0 });
    if (d.data === null || d.data === undefined) throw new Error(t('history.previewUnavailable'));
    dataCache.current.set(versionId, d.data);
    return d.data;
  };

  const clearSelection = () => {
    setPreviewId(null);
    setPreviewLoadingId(null);
    setSelectedData(null);
    setPreviousData(null);
    setHasPrevious(false);
    setDiffUnavailable(false);
  };

  const loadPreview = async (v: Version, toggle = true) => {
    previewRequest.current?.abort();
    if (toggle && (previewId === v.id || previewLoadingId === v.id)) {
      clearSelection();
      return;
    }
    const controller = new AbortController();
    previewRequest.current = controller;
    setSelectedData(null);
    setPreviousData(null);
    setDiffUnavailable(false);
    setPreviewId(null);
    setPreviewLoadingId(v.id);
    setError(null);
    // Versions are newest first: the next entry is the one saved before.
    const previous = versions[versions.findIndex(item => item.id === v.id) + 1] ?? null;
    setHasPrevious(previous !== null);
    try {
      const [data, earlier] = await Promise.all([
        fetchVersionData(v.id, controller.signal),
        previous
          ? fetchVersionData(previous.id, controller.signal).catch(() => null)
          : Promise.resolve(null),
      ]);
      if (controller.signal.aborted) return;
      setSelectedData(data);
      setPreviousData(earlier);
      setDiffUnavailable(previous !== null && earlier === null);
      setView(previous !== null && earlier !== null ? 'diff' : 'preview');
      setPreviewId(v.id);
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof ApiError && cause.status ? t('history.previewErrorStatus', { status: cause.status }) : cause instanceof Error ? cause.message : t('history.previewError'));
    } finally {
      if (!controller.signal.aborted) setPreviewLoadingId(null);
    }
  };

  const cancelConfirmation = () => {
    setConfirmation(null);
    restoreTrigger.current?.focus();
  };

  const restore = async (versionId: string) => {
    if (restoring || !canRestore) return;
    setRestoring(versionId);
    onRestoringChange?.(true);
    setError(null);
    try {
      await api.post(`/api/pad/${padId}/versions/${versionId}/restore`);
      await onRestore();
      setConfirmation(null);
    } catch (cause) {
      setError(cause instanceof ApiError && cause.status ? t('history.restoreErrorStatus', { status: cause.status }) : cause instanceof Error ? cause.message : t('history.restoreError'));
    } finally {
      setRestoring(null);
      onRestoringChange?.(false);
    }
  };

  const fmt = (iso: string) => {
    const d = new Date(iso);
    return d.toLocaleString(i18n.language, { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
  };

  const reasonLabel = (r: string) => {
    if (r === 'manual') return t('history.reasonManual');
    if (r === 'pre-restore') return t('history.reasonPreRestore');
    return t('history.reasonAuto');
  };

  const selectedIndex = versions.findIndex(v => v.id === previewId);
  const selectedVersion = selectedIndex >= 0 ? versions[selectedIndex]! : null;
  const previousVersion = selectedIndex >= 0 ? versions[selectedIndex + 1] ?? null : null;
  const preview = selectedData === null ? null : versionText(selectedData);
  const diff = useMemo(
    () => (selectedData !== null && previousData !== null
      ? diffVersionData(previousData, selectedData)
      : null),
    [previousData, selectedData],
  );

  const navigateVersions = (event: React.KeyboardEvent) => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key) || restoring) return;
    const target = event.target instanceof HTMLElement
      ? event.target.closest<HTMLButtonElement>('.history-panel__item-main')
      : null;
    if (!target) return;
    const current = itemRefs.current.indexOf(target);
    if (current < 0 || versions.length === 0) return;
    event.preventDefault();
    const next = event.key === 'Home' ? 0
      : event.key === 'End' ? versions.length - 1
      : Math.min(versions.length - 1, Math.max(0, current + (event.key === 'ArrowDown' ? 1 : -1)));
    itemRefs.current[next]?.focus();
    const version = versions[next];
    if (version && version.id !== previewId) void loadPreview(version, false);
  };

  const canvasGroup = (kind: 'added' | 'removed' | 'modified', entries: CanvasElementChange[]) => {
    if (entries.length === 0) return null;
    const heading = kind === 'added' ? t('history.diffAdded')
      : kind === 'removed' ? t('history.diffRemoved')
      : t('history.diffModified');
    const sign = kind === 'added' ? '+' : kind === 'removed' ? '−' : '~';
    return (
      <div className={`history-panel__diff-group history-panel__diff-group--${kind}`}>
        <div className="history-panel__diff-group-title">{sign} {heading} ({entries.length})</div>
        <ul>
          {entries.slice(0, MAX_CANVAS_ENTRIES).map(entry => (
            <li key={entry.id}>
              <span className="history-panel__diff-element-type">{entry.elementType}</span>
              {entry.label !== entry.elementType && <span>{entry.label}</span>}
            </li>
          ))}
        </ul>
        {entries.length > MAX_CANVAS_ENTRIES && (
          <p className="history-panel__diff-more">{t('history.diffTruncated', { count: entries.length - MAX_CANVAS_ENTRIES })}</p>
        )}
      </div>
    );
  };

  const renderDiff = () => {
    if (!diff) return null;
    if (diff.kind === 'canvas') {
      const { added, removed, modified, byType } = diff.canvas;
      const total = added.length + removed.length + modified.length;
      return (
        <>
          <div className="history-panel__diff-summary" role="status">
            <span className="history-panel__diff-count history-panel__diff-count--added">
              {t('history.diffElementsAdded', { count: added.length })}
            </span>
            <span className="history-panel__diff-count history-panel__diff-count--removed">
              {t('history.diffElementsRemoved', { count: removed.length })}
            </span>
            <span className="history-panel__diff-count history-panel__diff-count--modified">
              {t('history.diffElementsModified', { count: modified.length })}
            </span>
          </div>
          {total === 0
            ? <p className="history-panel__empty">{t('history.diffNoChanges')}</p>
            : (
              <div className="history-panel__diff-body" tabIndex={0}>
                <ul className="history-panel__diff-by-type">
                  {Object.entries(byType).sort(([a], [b]) => a.localeCompare(b)).map(([type, counts]) => (
                    <li key={type}>
                      <span className="history-panel__diff-element-type">{type}</span>
                      <span>+{counts.added} −{counts.removed} ~{counts.modified}</span>
                    </li>
                  ))}
                </ul>
                {canvasGroup('added', added)}
                {canvasGroup('removed', removed)}
                {canvasGroup('modified', modified)}
              </div>
            )}
        </>
      );
    }
    const { added, removed, unchanged } = diff.lines;
    const rows = collapseDiffRows(diff.lines.rows);
    const shown = rows.slice(0, MAX_DIFF_ROWS);
    return (
      <>
        <div className="history-panel__diff-summary" role="status">
          <span className="history-panel__diff-count history-panel__diff-count--added">
            {t('history.diffAddedLines', { count: added })}
          </span>
          <span className="history-panel__diff-count history-panel__diff-count--removed">
            {t('history.diffRemovedLines', { count: removed })}
          </span>
          <span className="history-panel__diff-count">
            {t('history.diffUnchangedLines', { count: unchanged })}
          </span>
        </div>
        {added === 0 && removed === 0
          ? <p className="history-panel__empty">{t('history.diffNoChanges')}</p>
          : (
            <div className="history-panel__diff-body history-panel__diff-body--lines" tabIndex={0}>
              {shown.map((row, index) => {
                if (row.type === 'gap') {
                  return (
                    <div key={index} className="history-panel__diff-row history-panel__diff-row--gap">
                      <span aria-hidden="true">⋯</span>
                      <span>{t('history.diffUnchangedLines', { count: row.count ?? 0 })}</span>
                    </div>
                  );
                }
                const sign = row.type === 'added' ? '+' : row.type === 'removed' ? '−' : ' ';
                const kindLabel = row.type === 'added' ? t('history.diffAdded')
                  : row.type === 'removed' ? t('history.diffRemoved')
                  : t('history.diffUnchanged');
                return (
                  <div
                    key={index}
                    className={`history-panel__diff-row history-panel__diff-row--${row.type}`}
                    aria-label={`${kindLabel}: ${row.text}`}
                  >
                    <span className="history-panel__diff-sign" aria-hidden="true">{sign}</span>
                    <span className="history-panel__diff-lineno" aria-hidden="true">
                      {row.afterLine ?? row.beforeLine ?? ''}
                    </span>
                    <span className="history-panel__diff-text">{row.text || ' '}</span>
                  </div>
                );
              })}
              {rows.length > shown.length && (
                <p className="history-panel__diff-more">
                  {t('history.diffTruncated', { count: rows.length - shown.length })}
                </p>
              )}
            </div>
          )}
      </>
    );
  };

  return (
    <section className="history-panel" aria-label={t('history.panelLabel')} onKeyDown={event => {
      if (event.key !== 'Escape' || restoring) return;
      event.preventDefault();
      event.stopPropagation();
      if (confirmation) cancelConfirmation();
      else onClose();
    }}>
      <div className="history-panel__header">
        <Clock size={14} aria-hidden="true" />
        <span>{t('history.heading')}</span>
        <button ref={closeRef} type="button" className="history-panel__close" onClick={onClose} aria-label={t('history.closeLabel')} disabled={restoring !== null}><X size={14} aria-hidden="true" /></button>
      </div>
      {!canRestore && restoreBlockedReason && (
        <div className="history-panel__hint" role="status">{restoreBlockedReason}</div>
      )}
      {versions.length > 1 && (
        <div className="history-panel__hint">{t('history.keyboardHint')}</div>
      )}
      <div className="history-panel__list" aria-busy={loading} onKeyDown={navigateVersions}>
        {loading && <div className="history-panel__empty" role="status">{t('editor.loading')}</div>}
        {!loading && !error && versions.length === 0 && (
          <div className="history-panel__empty">{t('history.emptySaved')}</div>
        )}
        {versions.map((v, index) => (
          <div key={v.id} className={`history-panel__item ${previewId === v.id ? 'history-panel__item--active' : ''}`}>
            <button
              ref={el => { itemRefs.current[index] = el; }}
              type="button"
              className="history-panel__item-main"
              onClick={() => void loadPreview(v)}
              aria-expanded={previewId === v.id}
              aria-controls={previewId === v.id ? 'history-version-preview' : undefined}
              disabled={restoring !== null}
            >
              <time className="history-panel__item-date" dateTime={v.created_at}>{fmt(v.created_at)}</time>
              <span className={`history-panel__item-reason history-panel__item-reason--${v.snapshot_reason}`}>
                {reasonLabel(v.snapshot_reason)}
              </span>
            </button>
            <button
              type="button"
              className="history-panel__restore-btn"
              onClick={event => { restoreTrigger.current = event.currentTarget; setConfirmation(v); }}
              disabled={restoring !== null || !canRestore}
              title={t('history.restoreTitle')}
              aria-label={t('history.restoreLabel', { date: fmt(v.created_at) })}
            >
              <RotateCcw size={14} aria-hidden="true" />
            </button>
          </div>
        ))}
      </div>
      {confirmation && (
        <div className="history-panel__confirmation" role="group" aria-labelledby="history-restore-title" aria-describedby="history-restore-description">
          <strong id="history-restore-title">{t('history.confirmTitle', { date: fmt(confirmation.created_at) })}</strong>
          <p id="history-restore-description">{t('history.confirmDescription')}</p>
          <div className="history-panel__confirmation-actions">
            <button ref={cancelRef} type="button" onClick={cancelConfirmation} disabled={restoring !== null}>{t('history.cancel')}</button>
            <button type="button" onClick={() => void restore(confirmation.id)} disabled={restoring !== null || !canRestore}>
              {restoring ? t('history.restoring') : t('history.confirmRestore')}
            </button>
          </div>
        </div>
      )}
      {error && <div className="history-panel__error" role="alert">{error}</div>}
      {previewLoadingId && <div className="history-panel__hint" role="status">{t('history.previewLoading')}</div>}
      {preview !== null && selectedVersion && (
        <section id="history-version-preview" className="history-panel__preview" aria-label={t('history.previewLabel')}>
          <div className="history-panel__preview-toolbar">
            <div className="history-panel__view-tabs" role="group" aria-label={t('history.diffLabel')}>
              <button
                type="button"
                aria-pressed={view === 'diff'}
                disabled={!diff}
                onClick={() => setView('diff')}
              >
                {t('history.diffTab')}
              </button>
              <button
                type="button"
                aria-pressed={view === 'preview'}
                onClick={() => setView('preview')}
              >
                {t('history.previewTab')}
              </button>
            </div>
            <button
              type="button"
              className="history-panel__diff-restore"
              onClick={event => { restoreTrigger.current = event.currentTarget; setConfirmation(selectedVersion); }}
              disabled={restoring !== null || !canRestore}
            >
              <RotateCcw size={13} aria-hidden="true" />
              {t('history.restoreTitle')}
            </button>
          </div>
          {view === 'diff' && diff && previousVersion ? (
            <section aria-label={t('history.diffLabel')}>
              <div className="history-panel__preview-label">
                {t('history.diffTitle', { date: fmt(previousVersion.created_at) })}
              </div>
              {renderDiff()}
            </section>
          ) : (
            <>
              <div className="history-panel__preview-label">{t('editor.preview')}</div>
              {!hasPrevious && <div className="history-panel__hint">{t('history.diffFirstVersion')}</div>}
              {diffUnavailable && <div className="history-panel__hint" role="status">{t('history.diffUnavailable')}</div>}
              {preview === '' ? <p className="history-panel__empty">{t('history.emptyVersion')}</p> : <pre className="history-panel__preview-content" tabIndex={0}>{preview.slice(0, 2000)}{preview.length > 2000 ? '…' : ''}</pre>}
            </>
          )}
        </section>
      )}
    </section>
  );
};

export default HistoryPanel;
