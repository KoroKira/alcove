import React, { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X, Upload, FolderOpen, CheckCircle, AlertCircle, Copy, MinusCircle } from 'lucide-react';
import { importRecallExport, type RecallImportReport } from '../lib/recallImport';
import './ObsidianImport.scss';

interface Props {
  onClose: () => void;
  onImported: (ids: string[]) => void;
}

/** Liste affichée plafonnée : un import réel compte ~12 000 cartes, le
 * rapport chiffré fait foi, pas 12 000 lignes de DOM. */
const MAX_RENDERED_RESULTS = 200;

export default function RecallImport({ onClose, onImported }: Props) {
  const { t } = useTranslation();
  const [report, setReport] = useState<RecallImportReport | null>(null);
  const [progress, setProgress] = useState(0);
  const [total, setTotal] = useState(0);
  const [importing, setImporting] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [emptyError, setEmptyError] = useState('');
  const fileRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);

  React.useEffect(() => {
    const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeRef.current?.focus();
    return () => {
      const destination = trigger?.isConnected && trigger !== document.body && trigger !== document.documentElement
        ? trigger
        : document.querySelector<HTMLElement>('[data-focus-return="add"]');
      destination?.focus();
    };
  }, []);

  const close = () => {
    if (!importing) onClose();
  };

  const handleDialogKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }
    if (event.key !== 'Tab') return;
    const focusable = Array.from(dialogRef.current?.querySelectorAll<HTMLElement>(
      'button:not(:disabled), a[href], input:not(:disabled):not([type="file"]), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]',
    ) ?? []);
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last?.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first?.focus();
    }
  };

  const runImport = async (files: File[]) => {
    if (importing || !files.length) return;
    setImporting(true);
    setEmptyError('');
    setReport(null);
    setProgress(0);
    setTotal(0);
    closeRef.current?.focus();
    try {
      const result = await importRecallExport(files, {
        onProgress: (completed, all) => { setProgress(completed); setTotal(all); },
      });
      setReport(result);
      const ids = result.results.flatMap(r => r.id ? [r.id] : []);
      if (ids.length) onImported(ids);
    } catch (cause) {
      setEmptyError(cause instanceof Error ? cause.message : t('recall.archiveError'));
    } finally {
      setImporting(false);
    }
  };

  const handleFiles = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files ? Array.from(e.target.files) : [];
    e.target.value = '';
    if (files.length) void runImport(files);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragging(false);
    if (e.dataTransfer.files) void runImport(Array.from(e.dataTransfer.files));
  };

  const pct = total ? Math.round((progress / total) * 100) : 0;
  const shown = report?.results.slice(0, MAX_RENDERED_RESULTS) ?? [];

  return (
    <div className="obs-import__backdrop" onClick={e => { if (e.target === e.currentTarget) close(); }}>
      <div ref={dialogRef} onKeyDown={handleDialogKeyDown} className="obs-import__panel" role="dialog" aria-modal="true" aria-busy={importing} aria-labelledby="recall-import-title">
        <div className="obs-import__header">
          <span id="recall-import-title" className="obs-import__header-title"><Upload size={13} /> {t('recall.title')}</span>
          <button
            ref={closeRef}
            className="obs-import__close"
            type="button"
            aria-label={importing ? t('recall.closeBusy') : t('recall.close')}
            aria-disabled={importing}
            title={importing ? t('recall.closeWait') : undefined}
            onClick={close}
          ><X size={14} /></button>
        </div>

        {!total && !report ? (
          <div
            className={`obs-import__drop${dragging ? ' obs-import__drop--over' : ''}`}
            onDragOver={e => { e.preventDefault(); setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={handleDrop}
          >
            <FolderOpen size={20} className="obs-import__drop-icon" />
            <div className="obs-import__drop-title">{t('recall.dropTitle')}</div>
            <div className="obs-import__drop-sub">{t('recall.dropSub')}</div>
            <div className="obs-import__drop-sub">{t('recall.dropNote')}</div>
            {emptyError && <div className="obs-import__empty-error" role="alert">{emptyError}</div>}
            <div className="obs-import__selection-actions">
              <button className="obs-import__folder-btn" onClick={() => fileRef.current?.click()}>
                {t('recall.selectFiles')}
              </button>
            </div>
            <input ref={fileRef} type="file" accept=".md,.zip" multiple style={{ display: 'none' }} onChange={handleFiles} />
          </div>
        ) : (
          <div className="obs-import__body">
            <div
              className="obs-import__prog-bar"
              role="progressbar"
              aria-label={t('recall.progressLabel')}
              aria-valuemin={0}
              aria-valuemax={total}
              aria-valuenow={progress}
              aria-valuetext={t('recall.processed', { progress, total })}
            >
              <div className="obs-import__prog-fill" style={{ width: `${pct}%` }} />
            </div>
            <div className="obs-import__counter" role="status" aria-live="polite" aria-atomic="true">
              {t('recall.processed', { progress, total })}
            </div>
            {report && (
              <div className="obs-import__counter" role="status">
                {t('recall.report', {
                  created: report.created,
                  duplicates: report.duplicates,
                  skipped: report.skipped,
                  errors: report.errors,
                  untriaged: report.untriaged,
                })}
              </div>
            )}
            <div className="obs-import__results">
              {shown.map((r, i) => (
                <div key={i} className={`obs-import__result${r.status === 'error' ? ' obs-import__result--err' : ''}`}>
                  {r.status === 'created' && <CheckCircle size={12} className="obs-import__result-icon--ok" />}
                  {r.status === 'duplicate' && <Copy size={12} />}
                  {r.status === 'skipped' && <MinusCircle size={12} />}
                  {r.status === 'error' && <AlertCircle size={12} className="obs-import__result-icon--err" />}
                  <span className="obs-import__result-name">{r.name}</span>
                  {r.reason && <span className="obs-import__result-err">{r.reason}</span>}
                </div>
              ))}
              {report && report.results.length > shown.length && (
                <div className="obs-import__result">
                  <span className="obs-import__result-name">
                    {t('recall.moreResults', { count: report.results.length - shown.length })}
                  </span>
                </div>
              )}
            </div>
          </div>
        )}

        {report && !importing && (
          <div className="obs-import__footer">
            <span className="obs-import__summary">
              {t('recall.summary', { count: report.created })}
            </span>
            <button className="obs-import__btn" type="button" onClick={close}>{t('common.close')}</button>
          </div>
        )}
      </div>
    </div>
  );
}
