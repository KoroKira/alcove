import React, { useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { X, Upload, FolderOpen, CheckCircle, AlertCircle } from 'lucide-react';
import { expandVaultZip, importObsidianFiles, planVaultImport, type ObsidianImportResult, type VaultImportPlan } from '../lib/obsidianImport';
import './ObsidianImport.scss';

interface Props {
  onClose: () => void;
  onImported: (ids: string[]) => void;
}

export default function ObsidianImport({ onClose, onImported }: Props) {
  const { t } = useTranslation();
  const [results, setResults] = useState<ObsidianImportResult[]>([]);
  const [failedFiles, setFailedFiles] = useState<File[]>([]);
  const [progress, setProgress] = useState(0);
  const [total, setTotal] = useState(0);
  const [done, setDone] = useState(false);
  const [importing, setImporting] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [emptyError, setEmptyError] = useState('');
  const [pending, setPending] = useState<{ files: File[]; plan: VaultImportPlan } | null>(null);
  const importKeys = useRef<WeakMap<File, string>>(new WeakMap());
  const fileRef = useRef<HTMLInputElement>(null);
  const folderRef = useRef<HTMLInputElement>(null);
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

  const prepareImport = async (inputFiles: File[]) => {
    if (importing) return;
    let files = inputFiles;
    const zips = files.filter(file => /\.zip$/i.test(file.name));
    if (zips.length) {
      try {
        const expanded = await Promise.all(zips.map(zip => expandVaultZip(zip)));
        files = [...files.filter(file => !/\.zip$/i.test(file.name)), ...expanded.flat()];
      } catch (cause) {
        setEmptyError(cause instanceof Error ? cause.message : t('obsidian.archiveError'));
        return;
      }
    }
    // Dry-run first: nothing is written until the plan is confirmed.
    const plan = planVaultImport(files);
    if (!plan.notes && !plan.databases) {
      setEmptyError(t('obsidian.emptyError'));
      return;
    }
    setEmptyError('');
    setPending({ files, plan });
  };

  const runImport = async (inputFiles: File[], retry = false) => {
    if (importing) return;
    const files = inputFiles;
    const plan = planVaultImport(files);
    if (!plan.notes && !plan.databases) {
      setEmptyError(t('obsidian.emptyError'));
      return;
    }
    setPending(null);

    setTotal(plan.total);
    setProgress(0);
    setDone(false);
    setEmptyError('');
    if (!retry) {
      importKeys.current = new WeakMap();
      setResults([]);
      setFailedFiles([]);
    }
    setImporting(true);
    closeRef.current?.focus();
    try {
      const imported = await importObsidianFiles(files, setProgress, fetch, importKeys.current);
      const fileByIdempotencyKey = new Map(files.map(file => [importKeys.current.get(file), file]));
      const failedNotes = imported.flatMap(result => result.error && result.idempotencyKey && fileByIdempotencyKey.has(result.idempotencyKey)
        ? [fileByIdempotencyKey.get(result.idempotencyKey)!]
        : []);
      setFailedFiles(failedNotes.length
        ? [...failedNotes, ...files.filter(file => !/\.(md|csv|html?)$/i.test(file.name))]
        : []);
      setResults(current => {
        if (!retry) return imported;
        const bySource = new Map(current.map(result => [result.idempotencyKey || result.sourceKey, result]));
        imported.forEach(result => bySource.set(result.idempotencyKey || result.sourceKey, result));
        return [...bySource.values()];
      });

      setDone(true);
      const ids = imported.flatMap(result => result.id ? [result.id] : []);
      if (ids.length) onImported(ids);
    } finally {
      setImporting(false);
    }
  };

  const handleFiles = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files ? Array.from(e.target.files) : [];
    e.target.value = '';
    if (files.length) void prepareImport(files);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragging(false);
    if (e.dataTransfer.files) void prepareImport(Array.from(e.dataTransfer.files));
  };

  const successCount = results.filter(r => !r.error && !r.skipped).length;
  const pct = total ? Math.round((progress / total) * 100) : 0;

  return (
    <div className="obs-import__backdrop" onClick={e => { if (e.target === e.currentTarget) close(); }}>
      <div ref={dialogRef} onKeyDown={handleDialogKeyDown} className="obs-import__panel" role="dialog" aria-modal="true" aria-busy={importing} aria-labelledby="obs-import-title">
        <div className="obs-import__header">
          <span id="obs-import-title" className="obs-import__header-title"><Upload size={13} /> {t('obsidian.title')}</span>
          <button
            ref={closeRef}
            className="obs-import__close"
            type="button"
            aria-label={importing ? t('obsidian.closeBusy') : t('obsidian.close')}
            aria-disabled={importing}
            title={importing ? t('obsidian.closeWait') : undefined}
            onClick={close}
          ><X size={14} /></button>
        </div>

        {pending && !total ? (
          <div className="obs-import__body">
            <div className="obs-import__plan-title">{t('obsidian.planTitle')}</div>
            <div className="obs-import__plan-line">
              {t('obsidian.planSummary', { notes: pending.plan.notes, databases: pending.plan.databases, folders: pending.plan.folders })}
            </div>
            {pending.plan.htmlPages > 0 && (
              <div className="obs-import__plan-line">{t('obsidian.planHtml', { count: pending.plan.htmlPages })}</div>
            )}
            {pending.plan.skippedDuplicates > 0 && (
              <div className="obs-import__plan-line">{t('obsidian.planDuplicates', { count: pending.plan.skippedDuplicates })}</div>
            )}
            {pending.plan.attachments > 0 && (
              <div className="obs-import__plan-line">
                {t('obsidian.planAttachments', { count: pending.plan.attachments })}
                {pending.plan.oversizedAttachments > 0 && ` ${t('obsidian.planOversized', { count: pending.plan.oversizedAttachments })}`}
              </div>
            )}
            {pending.plan.notionIds > 0 && (
              <div className="obs-import__plan-line">{t('obsidian.planNotion', { count: pending.plan.notionIds })}</div>
            )}
            <div className="obs-import__plan-line">{t('obsidian.planIdempotent')}</div>
            <div className="obs-import__selection-actions">
              <button className="obs-import__folder-btn" onClick={() => void runImport(pending.files)}>
                {t('obsidian.confirmImport')}
              </button>
              <button className="obs-import__folder-btn" onClick={() => setPending(null)}>
                {t('common.cancel')}
              </button>
            </div>
          </div>
        ) : !total ? (
          <div
            className={`obs-import__drop${dragging ? ' obs-import__drop--over' : ''}`}
            onDragOver={e => { e.preventDefault(); setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={handleDrop}
          >
            <FolderOpen size={20} className="obs-import__drop-icon" />
            <div className="obs-import__drop-title">{t('obsidian.dropTitle')}</div>
            <div className="obs-import__drop-sub">{t('obsidian.dropSub')}</div>
            <div className="obs-import__drop-sub">{t('obsidian.dropNote')}</div>
            {emptyError && <div className="obs-import__empty-error" role="alert">{emptyError}</div>}
            <div className="obs-import__selection-actions">
              <button className="obs-import__folder-btn" onClick={() => fileRef.current?.click()}>
                {t('obsidian.selectFiles')}
              </button>
              <button className="obs-import__folder-btn" onClick={() => folderRef.current?.click()}>
                {t('obsidian.selectFolder')}
              </button>
            </div>

            {/* Hidden inputs */}
            <input ref={fileRef} type="file" accept=".md,.csv,.html,.htm,.zip,.png,.jpg,.jpeg,.gif,.webp,.avif,.bmp,.pdf,.mp3,.wav,.ogg,.mp4,.webm" multiple style={{ display: 'none' }} onChange={handleFiles} />
            <input
              ref={folderRef}
              type="file"
              style={{ display: 'none' }}
              multiple
              // @ts-ignore
              webkitdirectory=""
              onChange={handleFiles}
            />
          </div>
        ) : (
          <div className="obs-import__body">
            <div
              className="obs-import__prog-bar"
              role="progressbar"
              aria-label={t('obsidian.progressLabel')}
              aria-valuemin={0}
              aria-valuemax={total}
              aria-valuenow={progress}
              aria-valuetext={t('obsidian.processed', { progress, total })}
            >
              <div className="obs-import__prog-fill" style={{ width: `${pct}%` }} />
            </div>
            <div className="obs-import__counter" role="status" aria-live="polite" aria-atomic="true">
              {t('obsidian.processed', { progress, total })}
            </div>
            <div className="obs-import__results">
              {results.map((r, i) => (
                <div key={i} className={`obs-import__result${r.error ? ' obs-import__result--err' : ''}`}>
                  {r.error
                    ? <AlertCircle size={12} className="obs-import__result-icon--err" />
                    : <CheckCircle size={12} className="obs-import__result-icon--ok" />
                  }
                  <span className="obs-import__result-name">{r.name}</span>
                  {r.error && <span className="obs-import__result-err">{r.error}</span>}
                  {!r.error && r.warning && <span className="obs-import__result-warn">{r.warning}</span>}
                </div>
              ))}
            </div>
          </div>
        )}

        {done && (
          <div className="obs-import__footer">
            <span className="obs-import__summary">
              {t('obsidian.summary', { count: successCount })}
            </span>
            {failedFiles.length > 0 && (
              <button className="obs-import__btn" onClick={() => void runImport(failedFiles, true)}>
                {t('obsidian.retryFailures', { count: failedFiles.length })}
              </button>
            )}
            <button className="obs-import__btn" type="button" onClick={close}>{t('common.close')}</button>
          </div>
        )}
      </div>
    </div>
  );
}
