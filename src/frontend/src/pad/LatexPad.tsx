import React, { useState, useEffect, useRef, useCallback } from 'react';
import Editor from '@monaco-editor/react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { Play, X, FileCode2 } from 'lucide-react';
import { useRetryOnReconnect } from '../hooks/useRetryOnReconnect';
import { retryStructuredSaveAfterMetadataChange } from '../lib/metadataConflict';
import { advanceStructuredPadDraftVersion, clearStructuredPadDraft, fetchAndSnapshotStructuredPadVersion, hasStructuredPadDraft, isStructuredPadDraftStale, readStructuredPadDraftRecord, removeStructuredPadDraft, writeStructuredPadDraft } from '../lib/structuredPadDraft';
import { enqueueSerializedSave } from '../lib/saveQueue';
import { Badge, Button, EmptyState, IconButton, Input, Skeleton } from '../ui/primitives';
import './LatexPad.scss';
import { apiFetch } from '../api/client';
import { editorFontSize } from '../lib/visualViewport';

function buildDefaultSource(t: TFunction): string {
  return `\\documentclass[12pt,a4paper]{article}
\\usepackage[utf8]{inputenc}
\\usepackage[T1]{fontenc}
\\usepackage{amsmath,amssymb}
\\usepackage{geometry}
\\geometry{margin=2.5cm}

\\title{${t('latex.templateTitle')}}
\\author{${t('latex.templateAuthor')}}
\\date{\\today}

\\begin{document}
\\maketitle

\\section{${t('latex.templateIntroduction')}}
${t('latex.templateWelcome')}

\\section{${t('latex.templateMathematics')}}
\\[
  E = mc^2 \\qquad
  \\int_0^\\infty e^{-x^2}\\,dx = \\frac{\\sqrt{\\pi}}{2}
\\]

\\end{document}
`;
}

interface LatexData { source: string; }

function readServerLatexData(value: unknown, defaultSource: string): { data: LatexData; updatedAt: string | null } {
  const response = value && typeof value === 'object' ? value as Record<string, unknown> : {};
  const body = response.data && typeof response.data === 'object'
    ? response.data as Record<string, unknown>
    : response;
  const source = typeof body.source === 'string'
    ? body.source
    : typeof body.content === 'string'
      ? body.content
      : defaultSource;
  const updatedAt = typeof response.updated_at === 'string'
    ? response.updated_at
    : typeof body.updated_at === 'string'
      ? body.updated_at
      : null;
  return { data: { source }, updatedAt };
}

interface Props {
  padId: string;
  globalThemeDark?: boolean;
}

export default function LatexPad({ padId, globalThemeDark = true }: Props) {
  const { t } = useTranslation();
  const defaultSourceRef = useRef<string | null>(null);
  if (defaultSourceRef.current === null) defaultSourceRef.current = buildDefaultSource(t);
  const defaultSource = defaultSourceRef.current;
  const [source, setSource] = useState(defaultSource);
  const [pdfUrl, setPdfUrl] = useState<string | null>(null);
  const [log, setLog] = useState<string | null>(null);
  const [logOpen, setLogOpen] = useState(false);
  const [status, setStatus] = useState<'idle' | 'compiling' | 'ok' | 'err'>('idle');
  const [autoCompile, setAutoCompile] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved'>('idle');
  const [conflict, setConflict] = useState(false);
  const [draftRestored, setDraftRestored] = useState(false);
  const [draftAvailable, setDraftAvailable] = useState(false);
  const [draftStorageError, setDraftStorageError] = useState(false);
  const [pendingDraft, setPendingDraft] = useState<LatexData | null>(null);
  const autoTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const saveQueue = useRef<Promise<void>>(Promise.resolve());
  const savedPdfUrl = useRef<string | null>(null);
  const padIdRef = useRef(padId);
  const sourceRef = useRef(defaultSource);
  const lastUpdatedAt = useRef<string | null>(null);
  const persistedData = useRef<LatexData>({ source: defaultSource });

  padIdRef.current = padId;

  const loadPad = useCallback(async () => {
    setLoaded(false);
    setLoadError(null);
    setSaveError(null);
    setSaveState('idle');
    setConflict(false);
    setPendingDraft(null);
    try {
      const response = await apiFetch(`/api/pad/${encodeURIComponent(padId)}`);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const rawData = await response.json();
      if (padIdRef.current !== padId) return;

      const { data: serverData, updatedAt: serverUpdatedAt } = readServerLatexData(rawData, defaultSource);
      const draft = readStructuredPadDraftRecord<LatexData>(padId);
      lastUpdatedAt.current = serverUpdatedAt;
      persistedData.current = serverData;
      setDraftAvailable(Boolean(draft));
      setDraftStorageError(false);

      if (draft && isStructuredPadDraftStale(draft, serverUpdatedAt)) {
        sourceRef.current = serverData.source;
        setSource(serverData.source);
        setPendingDraft(draft.data);
        setConflict(true);
      } else if (draft) {
        sourceRef.current = draft.data.source;
        setSource(draft.data.source);
        setPendingDraft(draft.data);
        setDraftRestored(true);
      } else {
        sourceRef.current = serverData.source;
        setSource(serverData.source);
        setDraftRestored(false);
      }
      setLoaded(true);
    } catch (error) {
      if (padIdRef.current === padId) {
        setLoadError(error instanceof Error ? error.message : t('latex.networkError'));
      }
    }
  }, [padId, defaultSource]); // t omitted: a language switch must not reload the pad

  useEffect(() => {
    if (saveTimer.current) clearTimeout(saveTimer.current);
    if (autoTimer.current) clearTimeout(autoTimer.current);
    setSource(defaultSource);
    sourceRef.current = defaultSource;
    setDraftRestored(false);
    setDraftAvailable(false);
    setDraftStorageError(false);
    setLoaded(false);
    void loadPad();
    return () => {
      if (saveTimer.current) clearTimeout(saveTimer.current);
      if (autoTimer.current) clearTimeout(autoTimer.current);
    };
  }, [padId, loadPad, defaultSource]);

  const save = useCallback((src: string, immediate = false, allowConflict = false) => {
    if (!loaded || (conflict && !allowConflict)) return;
    const savePadId = padId;
    const payload: LatexData = { source: src };
    const stored = writeStructuredPadDraft(savePadId, payload, lastUpdatedAt.current);
    setDraftAvailable(hasStructuredPadDraft(savePadId));
    setDraftStorageError(!stored);
    setSaveError(null);
    setSaveState('saving');
    setDraftRestored(false);
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => {
      void enqueueSerializedSave(saveQueue, async () => {
        if (padIdRef.current !== savePadId) return;
        try {
          let response = await apiFetch(`/api/pad/${encodeURIComponent(savePadId)}/data`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ data: payload, expected_updated_at: lastUpdatedAt.current }),
          });
          if (response.status === 409 && padIdRef.current === savePadId) {
            response = await retryStructuredSaveAfterMetadataChange(savePadId, persistedData.current, payload, apiFetch) ?? response;
          }
          if (response.status === 409) {
            if (padIdRef.current === savePadId) {
              setPendingDraft(readStructuredPadDraftRecord<LatexData>(savePadId)?.data ?? payload);
              setConflict(true);
              setSaveError(null);
              setSaveState('idle');
            }
            return;
          }
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          const result = await response.json().catch(() => null) as { updated_at?: unknown } | null;
          if (typeof result?.updated_at === 'string') {
            if (padIdRef.current === savePadId) lastUpdatedAt.current = result.updated_at;
            advanceStructuredPadDraftVersion(savePadId, payload, result.updated_at);
          }
          clearStructuredPadDraft(savePadId, payload);
          if (padIdRef.current !== savePadId) return;
          persistedData.current = payload;
          setDraftAvailable(hasStructuredPadDraft(savePadId));
          setDraftStorageError(false);
          setSaveError(null);
          setSaveState(sourceRef.current === payload.source ? 'saved' : 'saving');
        } catch (error) {
          if (padIdRef.current !== savePadId) return;
          setDraftAvailable(hasStructuredPadDraft(savePadId));
          setSaveError(error instanceof Error ? error.message : t('latex.networkError'));
          setSaveState('idle');
        }
      });
    }, immediate ? 0 : 500);
  }, [conflict, loaded, padId]);

  useRetryOnReconnect(Boolean(saveError) && !conflict, () => save(source, true));

  const useServerVersion = async () => {
    try {
      const response = await apiFetch(`/api/pad/${encodeURIComponent(padId)}`);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const rawData = await response.json();
      if (padIdRef.current !== padId) return;
      const { data: serverData, updatedAt } = readServerLatexData(rawData, defaultSource);
      lastUpdatedAt.current = updatedAt;
      persistedData.current = serverData;
      sourceRef.current = serverData.source;
      setSource(serverData.source);
      removeStructuredPadDraft(padId);
      setDraftAvailable(false);
      setDraftStorageError(false);
      setPendingDraft(null);
      setConflict(false);
      setSaveError(null);
      setDraftRestored(false);
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : t('latex.rereadServerError'));
    }
  };

  const keepLocalDraft = async () => {
    const localDraft = pendingDraft ?? readStructuredPadDraftRecord<LatexData>(padId)?.data;
    if (!localDraft) return;
    try {
      const updatedAt = await fetchAndSnapshotStructuredPadVersion(padId);
      if (padIdRef.current !== padId) return;
      lastUpdatedAt.current = updatedAt;
      setConflict(false);
      setSaveError(null);
      setPendingDraft(null);
      sourceRef.current = localDraft.source;
      setSource(localDraft.source);
      save(localDraft.source, true, true);
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : t('latex.protectServerError'));
    }
  };

  const compile = useCallback(async (src: string) => {
    setStatus('compiling');
    try {
      const res = await apiFetch('/api/latex/compile', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source: src }),
      });
      const data = await res.json();
      if (data.success && data.pdf) {
        const bytes = Uint8Array.from(atob(data.pdf), c => c.charCodeAt(0));
        const blob = new Blob([bytes], { type: 'application/pdf' });
        if (savedPdfUrl.current) URL.revokeObjectURL(savedPdfUrl.current);
        const url = URL.createObjectURL(blob);
        savedPdfUrl.current = url;
        setPdfUrl(url);
        setLog(data.log ?? null);
        setLogOpen(false);
        setStatus('ok');
      } else {
        setLog(data.log ?? t('latex.compileUnknownError'));
        setLogOpen(true);
        setStatus('err');
      }
    } catch {
      setLog(t('latex.serverUnreachable'));
      setLogOpen(true);
      setStatus('err');
    }
  }, []);

  useEffect(() => () => {
    if (savedPdfUrl.current) URL.revokeObjectURL(savedPdfUrl.current);
  }, []);

  const handleChange = (val: string | undefined) => {
    const next = val ?? '';
    sourceRef.current = next;
    setSource(next);
    setPendingDraft(null);
    save(next);
    if (autoCompile) {
      if (autoTimer.current) clearTimeout(autoTimer.current);
      autoTimer.current = setTimeout(() => compile(next), 1200);
    }
  };

  const monacoTheme = globalThemeDark ? 'vs-dark' : 'light';
  const statusLabel = status === 'compiling' ? t('latex.compiling') : status === 'ok' ? t('latex.compiled') : status === 'err' ? t('latex.compileError') : '';
  const statusMod = status === 'ok' ? '--ok' : status === 'err' ? '--err' : '--compiling';

  return (
    <div className="latex-pad">
      <div className="latex-pad__toolbar">
        <div className="latex-pad__toolbar-left">
          <span className="latex-pad__title">LaTeX</span>
          <Button size="sm" className="latex-pad__compile-btn" onClick={() => compile(source)} loading={status === 'compiling'} disabled={!loaded || conflict}>
            {status !== 'compiling' && <Play size={12} />} {t('latex.compile')}
          </Button>
          <label className="latex-pad__auto-label">
            <Input type="checkbox" className="latex-pad__auto-input" checked={autoCompile} onChange={e => setAutoCompile(e.target.checked)} />
            {t('latex.auto')}
          </label>
        </div>
        <div className="latex-pad__toolbar-right">
          {status !== 'idle' && (
            <span role="status" aria-live="polite">
              <Badge tone={status === 'ok' ? 'success' : status === 'err' ? 'danger' : 'accent'} className={`latex-pad__status latex-pad__status${statusMod}`}>{statusLabel}</Badge>
            </span>
          )}
          {saveState !== 'idle' && <span role="status" aria-live="polite">{saveState === 'saving' ? t('editor.saving') : t('editor.saved')}</span>}
        </div>
      </div>

      {loadError && <div role="alert" className="latex-pad__save-alert">{t('latex.loadError', { error: loadError })} <Button size="sm" onClick={() => void loadPad()}>{t('latex.retry')}</Button></div>}
      {draftRestored && !conflict && <div role="status" className="latex-pad__save-alert">{t('latex.draftRecovered')} <Button size="sm" onClick={() => save(source, true)}>{t('latex.saveNow')}</Button></div>}
      {saveError && !conflict && <div role="alert" className="latex-pad__save-alert">{t('latex.saveFailed', { error: saveError })} {draftAvailable ? t('latex.draftKept') : draftStorageError ? t('latex.draftCopyFailed') : ''} <Button size="sm" onClick={() => save(source, true)}>{t('latex.retry')}</Button></div>}
      {conflict && <div role="alert" className="latex-pad__save-alert">
        {t('latex.conflict')}
        {saveError && <span>{saveError}</span>}
        <Button size="sm" onClick={() => void keepLocalDraft()}>{t('latex.keepDraft')}</Button>
        <Button variant="ghost" size="sm" onClick={() => void useServerVersion()}>{t('latex.useServer')}</Button>
      </div>}
      {!loaded && !loadError && (
        <div role="status" className="latex-pad__save-alert latex-pad__loading">
          <span>{t('latex.loadingDocument')}</span>
          <Skeleton width="55%" height="var(--ap-space-3)" />
          <Skeleton width="80%" height="var(--ap-space-3)" />
        </div>
      )}

      <div className="latex-pad__body">
        <div className="latex-pad__editor">
          <Editor
            value={source}
            onChange={handleChange}
            language="latex"
            theme={monacoTheme}
            options={{
              ariaLabel: t('latex.editorLabel'),
              readOnly: !loaded || conflict,
              fontSize: editorFontSize(13, window.innerWidth), // >=16px on phones, no iOS focus zoom (#117)
              minimap: { enabled: false },
              wordWrap: 'on',
              lineNumbers: 'on',
              padding: { top: 12 },
              scrollBeyondLastLine: false,
              fontLigatures: true,
            }}
          />
        </div>

        <div className="latex-pad__preview">
          {pdfUrl ? (
            <iframe className="latex-pad__pdf-frame" src={pdfUrl} title={t('latex.pdfTitle')} />
          ) : (
            status === 'compiling' ? (
              <div className="latex-pad__placeholder latex-pad__placeholder--compiling" aria-hidden="true">
                <Skeleton width="70%" height="var(--ap-space-4)" />
                <Skeleton width="85%" height="var(--ap-space-4)" />
                <Skeleton width="60%" height="var(--ap-space-4)" />
              </div>
            ) : (
              <div className="latex-pad__placeholder">
                <EmptyState
                  icon={<FileCode2 aria-hidden="true" />}
                  title={t('latex.emptyTitle')}
                  description={t('latex.emptyDescription')}
                />
              </div>
            )
          )}

          {logOpen && log && (
            <div className="latex-pad__log">
              <div className="latex-pad__log-header">
                <span>{t('latex.logTitle')}</span>
                <IconButton label={t('latex.closeLog')} size="sm" className="latex-pad__log-close" onClick={() => setLogOpen(false)}><X size={13} /></IconButton>
              </div>
              <div className="latex-pad__log-body">{log}</div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
