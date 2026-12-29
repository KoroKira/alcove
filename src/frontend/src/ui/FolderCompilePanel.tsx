/**
 * Folder compiler (#500): pick an existing folder, validate the
 * proposed plan, compile it into a sourced briefing. Every bullet
 * shown here already carries a verified citation (server-side,
 * deterministic, no LLM -- `services/folder_compile.py`); this panel
 * only drives the folder/plan choice and renders what the backend
 * already composed. A plan section with no source becomes an
 * explicit hole, never a silently dropped claim.
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, Copy, Download, FileStack, History, Plus, Quote, X } from 'lucide-react';
import { fetchLibrarySummary } from '../lib/padLibrary';
import {
  MAX_SECTIONS,
  compilationToMarkdown,
  compileFolder,
  defaultPlan,
  getFolderCompilation,
  getFolderCompilationVersion,
  type CompilationVersion,
} from '../lib/folderCompile';
import { downloadMarkdown } from '../lib/exportUtils';
import { Button, EmptyState, IconButton, Input, Select, useToast } from './primitives';
import './FolderCompilePanel.scss';

interface Props {
  initialFolder?: string | undefined;
  onClose: () => void;
  onSelectPad: (padId: string) => void;
}

const FolderCompilePanel: React.FC<Props> = ({ initialFolder, onClose, onSelectPad }) => {
  const { t } = useTranslation();
  const { toast } = useToast();

  const [folders, setFolders] = useState<string[]>([]);
  const [folder, setFolder] = useState(initialFolder ?? '');
  const [plan, setPlan] = useState<string[]>(defaultPlan());
  const [latest, setLatest] = useState<CompilationVersion | null>(null);
  const [history, setHistory] = useState<CompilationVersion[]>([]);
  const [showHistory, setShowHistory] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [compiling, setCompiling] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchLibrarySummary()
      .then(summary => {
        if (cancelled) return;
        const names = Array.from(
          new Set(summary.folders.map(f => f.folder).filter((f): f is string => !!f)),
        ).sort((a, b) => a.localeCompare(b));
        setFolders(names);
      })
      .catch(() => { /* picker stays empty; compiling still works if a folder was pre-selected */ });
    return () => { cancelled = true; };
  }, []);

  const loadHistory = useCallback((name: string) => {
    setLoadingHistory(true);
    setError(null);
    getFolderCompilation(name)
      .then(({ latest: l, history: h }) => {
        setLatest(l);
        setHistory(h);
        if (l?.plan) setPlan(l.plan);
      })
      .catch(() => { setLatest(null); setHistory([]); })
      .finally(() => setLoadingHistory(false));
  }, []);

  useEffect(() => {
    if (folder) loadHistory(folder);
    else { setLatest(null); setHistory([]); }
  }, [folder, loadHistory]);

  const updateSection = (index: number, value: string) => {
    setPlan(p => p.map((s, i) => (i === index ? value : s)));
  };
  const removeSection = (index: number) => {
    setPlan(p => p.filter((_, i) => i !== index));
  };
  const addSection = () => {
    setPlan(p => (p.length >= MAX_SECTIONS ? p : [...p, '']));
  };

  const canCompile = folder.trim().length > 0 && plan.some(s => s.trim().length > 0);

  const runCompile = useCallback(async () => {
    setCompiling(true);
    setError(null);
    try {
      const result = await compileFolder(folder, plan.filter(s => s.trim().length > 0));
      setLatest(result);
      setHistory(h => [result, ...h].slice(0, 20));
    } catch (err) {
      setError(err instanceof Error ? err.message : t('folderCompile.notFound'));
    } finally {
      setCompiling(false);
    }
  }, [folder, plan, t]);

  const loadVersion = useCallback((version: number) => {
    if (!folder) return;
    getFolderCompilationVersion(folder, version)
      .then(v => setLatest(v))
      .catch(() => { /* keep the current view on failure */ });
  }, [folder]);

  const markdown = useMemo(
    () => (latest && latest.sections ? compilationToMarkdown(latest, folder) : ''),
    [latest, folder],
  );

  const exportMarkdown = () => {
    if (!markdown) return;
    downloadMarkdown(markdown, folder || 'dossier');
  };
  const copyMarkdown = async () => {
    if (!markdown) return;
    try {
      await navigator.clipboard.writeText(markdown);
      toast({ message: t('folderCompile.copySuccess'), tone: 'success' });
    } catch {
      // Clipboard permission denied: the download button still works.
    }
  };

  const folderOptions = folders.map(f => ({ value: f, label: f }));

  return (
    <div className="folder-compile-panel">
      <div className="folder-compile-panel__header">
        <h2>
          <FileStack size={15} aria-hidden="true" />
          {t('folderCompile.title')}
        </h2>
        <IconButton label={t('folderCompile.close')} size="sm" onClick={onClose}>
          <X size={16} />
        </IconButton>
      </div>
      <div className="folder-compile-panel__scroll">
        <p className="folder-compile-panel__subtitle">{t('folderCompile.subtitle')}</p>

        {folders.length > 0 ? (
          <Select
            label={t('folderCompile.folderLabel')}
            value={folder}
            onChange={setFolder}
            placeholder={t('folderCompile.folderPickerPlaceholder')}
            options={folderOptions}
            size="sm"
          />
        ) : (
          <p className="folder-compile-panel__notice">{t('folderCompile.folderPickerEmpty')}</p>
        )}

        <h3 className="folder-compile-panel__section-title">{t('folderCompile.planLabel')}</h3>
        <p className="folder-compile-panel__hint">{t('folderCompile.planHint')}</p>
        <ul className="folder-compile-panel__plan">
          {plan.map((section, index) => (
            <li key={index} className="folder-compile-panel__plan-row">
              <Input
                value={section}
                onChange={e => updateSection(index, e.target.value)}
                placeholder={t('folderCompile.sectionPlaceholder')}
                maxLength={120}
              />
              <IconButton
                label={t('folderCompile.removeSection', { title: section || t('folderCompile.sectionPlaceholder') })}
                size="sm"
                onClick={() => removeSection(index)}
              >
                <X size={14} />
              </IconButton>
            </li>
          ))}
        </ul>
        <Button variant="ghost" size="sm" onClick={addSection} disabled={plan.length >= MAX_SECTIONS}>
          <Plus size={14} aria-hidden="true" /> {t('folderCompile.addSection')}
        </Button>

        {error && <p className="folder-compile-panel__notice" role="alert">{error}</p>}

        <div className="folder-compile-panel__actions">
          <Button variant="primary" size="sm" loading={compiling} disabled={!canCompile} onClick={runCompile}>
            {compiling ? t('folderCompile.compiling') : (latest ? t('folderCompile.recompile') : t('folderCompile.compile'))}
          </Button>
        </div>

        {latest && latest.sections && (
          <div className="folder-compile-panel__result">
            <div className="folder-compile-panel__meta">
              <span>{t('folderCompile.coverage', {
                cited: (latest.sections.length - latest.holes.length), total: latest.sections.length,
              })}</span>
              <span>{t('folderCompile.padsConsidered', { count: latest.pads_considered })}</span>
              {latest.created_at && <span>{t('folderCompile.generatedAt', { date: new Date(latest.created_at).toLocaleString() })}</span>}
            </div>
            {latest.pads_truncated && (
              <p className="folder-compile-panel__notice">
                {t('folderCompile.padsTruncated', { count: latest.pads_considered })}
              </p>
            )}
            {latest.sections_truncated && (
              <p className="folder-compile-panel__notice">
                {t('folderCompile.sectionsTruncated', { count: latest.sections.length })}
              </p>
            )}

            <h3 className="folder-compile-panel__section-title">{t('folderCompile.resultTitle')}</h3>
            {latest.sections.map((section, i) => (
              <div key={i} className="folder-compile-panel__result-section">
                <h4>
                  {section.title}
                  {section.status === 'hole' && <AlertTriangle size={13} aria-hidden="true" />}
                </h4>
                {section.status === 'hole' || section.bullets.length === 0 ? (
                  <p className="folder-compile-panel__hole">
                    {t('folderCompile.holeItem', { title: section.title })}
                  </p>
                ) : (
                  <ul className="folder-compile-panel__bullets">
                    {section.bullets.map((bullet, j) => (
                      <li key={j}>
                        <button
                          type="button"
                          className="folder-compile-panel__citation"
                          title={bullet.citation.quote}
                          onClick={() => onSelectPad(bullet.citation.pad_id)}
                        >
                          <Quote size={11} aria-hidden="true" />
                          <span className="folder-compile-panel__citation-quote">{bullet.citation.quote}</span>
                          <span className="folder-compile-panel__citation-pad">
                            {t('folderCompile.citationFrom', { title: bullet.citation.pad_title })}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ))}

            <h3 className="folder-compile-panel__section-title">{t('folderCompile.holesTitle')}</h3>
            <div className="folder-compile-panel__holes">
              <strong>{t('folderCompile.holesLabel')}</strong>
              {latest.holes.length === 0 ? (
                <p>{t('folderCompile.holesEmpty')}</p>
              ) : (
                <ul>
                  {latest.holes.map(h => <li key={h}>{t('folderCompile.holeItem', { title: h })}</li>)}
                </ul>
              )}
            </div>
            <div className="folder-compile-panel__holes">
              <strong>{t('folderCompile.contradictionsLabel')}</strong>
              {(latest.contradictions ?? []).length === 0 ? (
                <p>{t('folderCompile.contradictionsEmpty')}</p>
              ) : (
                <ul>
                  {(latest.contradictions ?? []).map((c, i) => (
                    <li key={i}>
                      {t('folderCompile.contradictionNote', { title: c.section })}
                      <ul className="folder-compile-panel__bullets">
                        {c.citations.map((citation, j) => (
                          <li key={j}>
                            <button
                              type="button"
                              className="folder-compile-panel__citation"
                              title={citation.quote}
                              onClick={() => onSelectPad(citation.pad_id)}
                            >
                              <Quote size={11} aria-hidden="true" />
                              <span className="folder-compile-panel__citation-quote">{citation.quote}</span>
                              <span className="folder-compile-panel__citation-pad">
                                {t('folderCompile.citationFrom', { title: citation.pad_title })}
                              </span>
                            </button>
                          </li>
                        ))}
                      </ul>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="folder-compile-panel__export">
              <Button variant="ghost" size="sm" onClick={exportMarkdown}>
                <Download size={14} aria-hidden="true" /> {t('folderCompile.exportMarkdown')}
              </Button>
              <Button variant="ghost" size="sm" onClick={copyMarkdown}>
                <Copy size={14} aria-hidden="true" /> {t('folderCompile.copyMarkdown')}
              </Button>
            </div>
          </div>
        )}

        {!latest && !loadingHistory && folder && (
          <EmptyState icon={<FileStack size={22} />} title={t('folderCompile.emptyState')} />
        )}

        {history.length > 0 && (
          <div className="folder-compile-panel__history">
            <button
              type="button"
              className="folder-compile-panel__toggle"
              onClick={() => setShowHistory(v => !v)}
              aria-expanded={showHistory}
            >
              <History size={13} aria-hidden="true" />
              {t('folderCompile.historyLabel')}
            </button>
            {showHistory && (
              <ul className="folder-compile-panel__history-list">
                {history.map(entry => (
                  <li key={entry.version}>
                    <button type="button" onClick={() => loadVersion(entry.version)}>
                      {t('folderCompile.historyEntry', {
                        version: entry.version,
                        date: entry.created_at ? new Date(entry.created_at).toLocaleString() : '',
                      })}
                    </button>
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

export default FolderCompilePanel;
