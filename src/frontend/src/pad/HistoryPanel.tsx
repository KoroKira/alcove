import React, { useEffect, useRef, useState } from 'react';
import { X, RotateCcw, Clock } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { api, ApiError } from '../api/client';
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
  data?: { content?: unknown };
}

interface Props {
  padId: string;
  onClose: () => void;
  onRestore: () => void | Promise<void>;
  canRestore?: boolean;
  restoreBlockedReason?: string;
  onRestoringChange?: (restoring: boolean) => void;
}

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
  const [preview, setPreview] = useState<string | null>(null);
  const [previewId, setPreviewId] = useState<string | null>(null);
  const [previewLoadingId, setPreviewLoadingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const restoreTrigger = useRef<HTMLButtonElement | null>(null);
  const previewRequest = useRef<AbortController | null>(null);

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
    setPreview(null);
    setPreviewId(null);
    setPreviewLoadingId(null);
    setConfirmation(null);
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

  const loadPreview = async (v: Version) => {
    previewRequest.current?.abort();
    setPreview(null);
    if (previewId === v.id || previewLoadingId === v.id) {
      setPreviewId(null);
      setPreviewLoadingId(null);
      return;
    }
    const controller = new AbortController();
    previewRequest.current = controller;
    setPreviewId(null);
    setPreviewLoadingId(v.id);
    setError(null);
    try {
      const d = await api.get<VersionPreviewResponse>(`/api/pad/${padId}/versions/${v.id}`, { signal: controller.signal, retries: 0 });
      if (!d.data) throw new Error(t('history.previewUnavailable'));
      if (controller.signal.aborted) return;
      setPreview(typeof d.data.content === 'string' ? d.data.content : JSON.stringify(d.data, null, 2));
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
      <div className="history-panel__list" aria-busy={loading}>
        {loading && <div className="history-panel__empty" role="status">{t('editor.loading')}</div>}
        {!loading && !error && versions.length === 0 && (
          <div className="history-panel__empty">{t('history.emptySaved')}</div>
        )}
        {versions.map(v => (
          <div key={v.id} className={`history-panel__item ${previewId === v.id ? 'history-panel__item--active' : ''}`}>
            <button type="button" className="history-panel__item-main" onClick={() => void loadPreview(v)} aria-expanded={previewId === v.id} aria-controls={previewId === v.id ? 'history-version-preview' : undefined} disabled={restoring !== null}>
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
      {preview !== null && (
        <section id="history-version-preview" className="history-panel__preview" aria-label={t('history.previewLabel')}>
          <div className="history-panel__preview-label">{t('editor.preview')}</div>
          {preview === '' ? <p className="history-panel__empty">{t('history.emptyVersion')}</p> : <pre className="history-panel__preview-content" tabIndex={0}>{preview.slice(0, 2000)}{preview.length > 2000 ? '…' : ''}</pre>}
        </section>
      )}
    </section>
  );
};

export default HistoryPanel;
