import React, { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../api/client';
import { Button } from './primitives';
import './RestoreArchive.scss';

/**
 * Export / one-click restore (issue #59), in Settings.
 *
 * Restore is a two-step, non-destructive flow: picking an export archive
 * runs a server dry-run (POST /api/pad/restore/preview) and shows exactly
 * what would be created; only the explicit confirm button applies it
 * (POST /api/pad/restore). Restored pads are always fresh private copies
 * owned by the importer — nothing existing is overwritten.
 */

interface RestoreIssue {
  code: string;
  message: string;
  pad_id?: string;
}

interface RestorePreview {
  valid: boolean;
  exported_at?: string | null;
  source_username?: string | null;
  archive_bytes: number;
  counts: {
    pads: number;
    active_pads: number;
    trashed_pads: number;
    flashcards: number;
    folders: number;
  };
  folders: string[];
  name_collisions: number;
  errors: RestoreIssue[];
  warnings: RestoreIssue[];
}

interface RestoreReport {
  restored_pads: number;
  restored_trashed_pads: number;
  skipped_trashed_pads: number;
  flashcards_created: number;
  flashcards_skipped_duplicates: number;
  folders_added: string[];
  name_collisions: number;
  warnings: RestoreIssue[];
}

type Phase = 'idle' | 'previewing' | 'preview' | 'applying' | 'done';

const MAX_ARCHIVE_BYTES = 100 * 1024 * 1024;

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

export default function RestoreArchive() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const fileInputId = useId();
  const fileRef = useRef<File | null>(null);
  const [phase, setPhase] = useState<Phase>('idle');
  const [fileName, setFileName] = useState('');
  const [preview, setPreview] = useState<RestorePreview | null>(null);
  const [report, setReport] = useState<RestoreReport | null>(null);
  const [error, setError] = useState('');
  const previewTitleRef = useRef<HTMLHeadingElement>(null);
  const reportTitleRef = useRef<HTMLHeadingElement>(null);
  const [includeTrash, setIncludeTrash] = useState(true);
  const [includeFlashcards, setIncludeFlashcards] = useState(true);

  // Keyboard / screen-reader journey (#33): picking a file used to drop
  // focus to <body> when the preview replaced the picker state, so the
  // dry-run result was never announced and Tab restarted from the top.
  // Move focus to the preview (then report) heading instead; it is
  // tabIndex=-1 so it never enters the normal tab order.
  useEffect(() => {
    if (phase === 'preview') previewTitleRef.current?.focus();
    if (phase === 'done') reportTitleRef.current?.focus();
  }, [phase]);

  const downloadExport = () => {
    const a = document.createElement('a');
    a.href = '/api/pad/export/zip';
    a.download = 'alcove-export.zip';
    a.click();
  };

  const onPickFile = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    setError('');
    setReport(null);
    setPreview(null);
    if (!file.name.toLowerCase().endsWith('.zip')) {
      setError(t('restore.notZip'));
      return;
    }
    if (file.size > MAX_ARCHIVE_BYTES) {
      setError(t('restore.tooLarge', { size: formatBytes(MAX_ARCHIVE_BYTES) }));
      return;
    }
    fileRef.current = file;
    setFileName(file.name);
    setPhase('previewing');
    try {
      const body = new FormData();
      body.append('file', file);
      const response = await apiFetch('/api/pad/restore/preview', {
        method: 'POST',
        body,
      });
      if (!response.ok) {
        throw new Error(t('restore.previewFailed'));
      }
      setPreview((await response.json()) as RestorePreview);
      setPhase('preview');
    } catch (cause) {
      setPhase('idle');
      setError(cause instanceof Error && cause.message ? cause.message : t('restore.previewFailed'));
    }
  };

  const applyRestore = async () => {
    const file = fileRef.current;
    if (!file || !preview?.valid || phase === 'applying') return;
    setPhase('applying');
    setError('');
    try {
      const body = new FormData();
      body.append('file', file);
      body.append('include_trash', String(includeTrash));
      body.append('include_flashcards', String(includeFlashcards));
      const response = await apiFetch('/api/pad/restore', { method: 'POST', body });
      if (!response.ok) {
        throw new Error(t('restore.applyFailed'));
      }
      setReport((await response.json()) as RestoreReport);
      setPhase('done');
      await queryClient.invalidateQueries({ queryKey: ['padTabs'] });
    } catch (cause) {
      setPhase('preview');
      setError(cause instanceof Error && cause.message ? cause.message : t('restore.applyFailed'));
    }
  };

  return (
    <div className="restore-archive">
      <h3 className="restore-archive__title">{t('restore.title')}</h3>
      <p className="restore-archive__intro">{t('restore.intro')}</p>

      <div className="restore-archive__actions">
        <Button variant="ghost" onClick={downloadExport}>
          {t('restore.exportButton')}
        </Button>
        {/* Input first so :focus-visible + label can paint the ring on
            the visible label; the input itself is 1px/opacity 0, so
            focusing it alone showed no visible focus at all. */}
        <input
          id={fileInputId}
          className="restore-archive__file"
          type="file"
          accept=".zip,application/zip"
          onChange={onPickFile}
        />
        <label className="restore-archive__pick" htmlFor={fileInputId}>
          {t('restore.pickButton')}
        </label>
      </div>
      {fileName ? <p className="restore-archive__filename">{fileName}</p> : null}
      {phase === 'previewing' ? (
        <p className="restore-archive__status" role="status">{t('restore.previewing')}</p>
      ) : null}
      {error ? (
        <p className="restore-archive__error" role="alert">{error}</p>
      ) : null}

      {preview && phase !== 'done' ? (
        <div className="restore-archive__preview">
          <h4 className="restore-archive__preview-title" ref={previewTitleRef} tabIndex={-1}>
            {t('restore.previewTitle')}
          </h4>
          {preview.valid ? (
            <>
              <ul className="restore-archive__counts">
                <li>{t('restore.countPads', { count: preview.counts.active_pads })}</li>
                <li>{t('restore.countTrashed', { count: preview.counts.trashed_pads })}</li>
                <li>{t('restore.countFlashcards', { count: preview.counts.flashcards })}</li>
                <li>{t('restore.countFolders', { count: preview.counts.folders })}</li>
                <li>{t('restore.archiveSize', { size: formatBytes(preview.archive_bytes) })}</li>
              </ul>
              {preview.exported_at ? (
                <p className="restore-archive__meta">
                  {t('restore.exportedAt', { date: preview.exported_at.slice(0, 10) })}
                  {preview.source_username
                    ? ` · ${t('restore.sourceUser', { username: preview.source_username })}`
                    : ''}
                </p>
              ) : null}
              {preview.name_collisions > 0 ? (
                <p className="restore-archive__meta">
                  {t('restore.collisions', { count: preview.name_collisions })}
                </p>
              ) : null}
              <p className="restore-archive__meta">{t('restore.nonDestructive')}</p>
              <label className="restore-archive__option">
                <input
                  type="checkbox"
                  checked={includeTrash}
                  onChange={(event) => setIncludeTrash(event.target.checked)}
                />
                {t('restore.includeTrash')}
              </label>
              <label className="restore-archive__option">
                <input
                  type="checkbox"
                  checked={includeFlashcards}
                  onChange={(event) => setIncludeFlashcards(event.target.checked)}
                />
                {t('restore.includeFlashcards')}
              </label>
            </>
          ) : (
            <p className="restore-archive__error" role="alert">{t('restore.invalidArchive')}</p>
          )}
          {preview.errors.length > 0 ? (
            <ul className="restore-archive__issues restore-archive__issues--errors">
              {preview.errors.map((issue, index) => (
                <li key={`${issue.code}-${index}`}>{issue.message}</li>
              ))}
            </ul>
          ) : null}
          {preview.warnings.length > 0 ? (
            <ul className="restore-archive__issues">
              {preview.warnings.map((issue, index) => (
                <li key={`${issue.code}-${index}`}>{issue.message}</li>
              ))}
            </ul>
          ) : null}
          {preview.valid ? (
            <Button onClick={applyRestore} loading={phase === 'applying'}>
              {t('restore.confirmButton')}
            </Button>
          ) : null}
        </div>
      ) : null}

      {report && phase === 'done' ? (
        <div className="restore-archive__report" role="status">
          <h4 className="restore-archive__preview-title" ref={reportTitleRef} tabIndex={-1}>
            {t('restore.doneTitle')}
          </h4>
          <ul className="restore-archive__counts">
            <li>{t('restore.donePads', { count: report.restored_pads })}</li>
            <li>{t('restore.doneTrashed', { count: report.restored_trashed_pads })}</li>
            <li>{t('restore.doneFlashcards', { count: report.flashcards_created })}</li>
            <li>{t('restore.doneFolders', { count: report.folders_added.length })}</li>
          </ul>
          {report.warnings.length > 0 ? (
            <ul className="restore-archive__issues">
              {report.warnings.map((issue, index) => (
                <li key={`${issue.code}-${index}`}>{issue.message}</li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
