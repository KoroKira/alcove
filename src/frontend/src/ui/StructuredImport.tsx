/**
 * Shared dry-run → confirm → results dialog for the three structured
 * imports (#468): DOCX, structured PDF and Confluence HTML-export zip.
 * All three backend endpoints return the same item shape (name, status,
 * warnings, stats, optional id) so one component covers them; DOCX/PDF
 * dry-run reports a single document, Confluence a page per zip entry.
 */
import React, { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X, Upload, FileText, FileArchive, CheckCircle, AlertTriangle, SkipForward, Clock } from 'lucide-react';
import { getWorkspaceScope } from '../lib/workspaceScope';
import { api, ApiError } from '../api/client';
import './ObsidianImport.scss';
import './StructuredImport.scss';

type Kind = 'docx' | 'pdf' | 'confluence';

interface Stats {
  headings: number;
  tables: number;
  images_mapped: number;
  images_unmapped: number;
  links_mapped: number;
  links_unmapped: number;
}

interface Item {
  name: string;
  status: 'would_create' | 'created' | 'duplicate' | 'skipped';
  warnings?: string[];
  stats?: Stats;
  id?: string;
  reason?: string;
}

interface Props {
  kind: Kind;
  onClose: () => void;
  onImported: (ids: string[]) => void;
}

const ENDPOINT: Record<Kind, string> = {
  docx: '/api/pad/import/docx',
  pdf: '/api/pad/import/pdf',
  confluence: '/api/pad/import/confluence-zip',
};

const ACCEPT: Record<Kind, string> = { docx: '.docx', pdf: '.pdf', confluence: '.zip' };

const ICON: Record<Kind, React.ReactNode> = {
  docx: <FileText size={13} />,
  pdf: <FileText size={13} />,
  confluence: <FileArchive size={13} />,
};

function normalize(kind: Kind, raw: unknown): { items: Item[]; warnings: string[] } {
  if (kind === 'confluence') {
    const r = raw as { items: Item[]; warnings?: string[] };
    return { items: r.items, warnings: r.warnings ?? [] };
  }
  const r = raw as { title: string; status: Item['status']; warnings?: string[]; stats?: Stats; id?: string };
  return { items: [{ name: r.title, status: r.status, warnings: r.warnings ?? [], ...(r.stats ? { stats: r.stats } : {}), ...(r.id ? { id: r.id } : {}) }], warnings: [] };
}

export default function StructuredImport({ kind, onClose, onImported }: Props) {
  const { t } = useTranslation();
  const [file, setFile] = useState<File>();
  const [items, setItems] = useState<Item[]>();
  const [warnings, setWarnings] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [done, setDone] = useState(false);
  const [dragging, setDragging] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const run = async (f: File, dryRun: boolean) => {
    setBusy(true);
    setError(undefined);
    try {
      const workspace = getWorkspaceScope();
      const params = new URLSearchParams({ dry_run: String(dryRun) });
      if (workspace) params.set('workspace_id', workspace);
      if (kind !== 'confluence') params.set('filename', f.name);
      const raw = await api.post<unknown>(`${ENDPOINT[kind]}?${params.toString()}`, { body: f });
      const { items: parsed, warnings: w } = normalize(kind, raw);
      setItems(parsed);
      setWarnings(w);
      setFile(dryRun ? f : undefined);
      setDone(!dryRun);
      if (!dryRun) {
        const ids = parsed.flatMap(i => i.id ? [i.id] : []);
        if (ids.length) onImported(ids);
      }
    } catch (e) {
      setError(e instanceof ApiError ? e.message : t('structuredImport.error'));
    } finally {
      setBusy(false);
    }
  };

  const handleFile = (f: File) => {
    if (busy) return;
    setItems(undefined);
    setDone(false);
    run(f, true);
  };

  const handleFiles = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (f) handleFile(f);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragging(false);
    const f = e.dataTransfer.files?.[0];
    if (f) handleFile(f);
  };

  const pendingCount = items?.filter(i => i.status === 'would_create').length ?? 0;
  const createdCount = items?.filter(i => i.status === 'created').length ?? 0;

  const statusIcon = (status: Item['status']) => {
    if (status === 'created') return <CheckCircle size={12} className="obs-import__result-icon--ok" />;
    if (status === 'duplicate' || status === 'skipped') return <SkipForward size={12} />;
    return <Clock size={12} className="structured-import__stat-icon" />;
  };

  const statusLabel = (status: Item['status']) => {
    if (status === 'would_create') return t('structuredImport.statusWouldCreate');
    if (status === 'created') return t('structuredImport.statusCreated');
    if (status === 'duplicate') return t('structuredImport.statusDuplicate');
    return t('structuredImport.statusSkipped');
  };

  return (
    <div className="obs-import__backdrop" onClick={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="obs-import__panel" role="dialog">
        <div className="obs-import__header">
          <span className="obs-import__header-title">{ICON[kind]} {t(`structuredImport.${kind}Title`)}</span>
          <button className="obs-import__close" onClick={onClose}><X size={14} /></button>
        </div>

        {error && <div role="alert" className="obs-import__empty-error">{error}</div>}
        {busy && <progress />}

        {!items ? (
          <div
            className={`obs-import__drop${dragging ? ' obs-import__drop--over' : ''}`}
            onDragOver={e => { e.preventDefault(); setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={handleDrop}
            onClick={() => fileRef.current?.click()}
          >
            <Upload size={20} className="obs-import__drop-icon" />
            <div className="obs-import__drop-title">{t(`structuredImport.${kind}DropTitle`)}</div>
            <div className="obs-import__drop-sub">{t(`structuredImport.${kind}DropSub`)}</div>
            <input ref={fileRef} type="file" accept={ACCEPT[kind]} style={{ display: 'none' }} onChange={handleFiles} />
          </div>
        ) : (
          <div className="obs-import__body">
            {!done && <div className="obs-import__plan-title">{t('structuredImport.previewTitle')}</div>}
            {warnings.length > 0 && (
              <div className="structured-import__global-warnings">
                {warnings.map((w, i) => <div key={i} className="obs-import__plan-line">{w}</div>)}
              </div>
            )}
            <div className="obs-import__results">
              {items.map((item, i) => (
                <div key={i} className="structured-import__item">
                  <div className={`obs-import__result${item.status === 'skipped' ? ' structured-import__result--skip' : ''}`}>
                    {statusIcon(item.status)}
                    <span className="obs-import__result-name">{item.name}</span>
                    <span className="structured-import__status">{statusLabel(item.status)}</span>
                  </div>
                  {item.stats && (
                    <div className="structured-import__stats">
                      {item.stats.headings > 0 && (
                        <span>{t('structuredImport.statHeadings', { count: item.stats.headings })}</span>
                      )}
                      {item.stats.tables > 0 && (
                        <span>{t('structuredImport.statTables', { count: item.stats.tables })}</span>
                      )}
                      {(item.stats.images_mapped + item.stats.images_unmapped) > 0 && (
                        <span>{t('structuredImport.statImagesMapped', {
                          count: item.stats.images_mapped + item.stats.images_unmapped,
                          mapped: item.stats.images_mapped,
                        })}</span>
                      )}
                      {(item.stats.links_mapped + item.stats.links_unmapped) > 0 && (
                        <span>{t('structuredImport.statLinksMapped', {
                          count: item.stats.links_mapped + item.stats.links_unmapped,
                          mapped: item.stats.links_mapped,
                        })}</span>
                      )}
                    </div>
                  )}
                  {item.reason && <div className="structured-import__warning">{item.reason}</div>}
                  {item.warnings && item.warnings.length > 0 && (
                    <div className="structured-import__warnings">
                      {item.warnings.map((w, wi) => <div key={wi} className="structured-import__warning">
                        <AlertTriangle size={10} /> {w}
                      </div>)}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {file && !done && (
          <div className="obs-import__footer">
            <button className="obs-import__btn" disabled={busy || pendingCount === 0} onClick={() => run(file, false)}>
              {t('structuredImport.confirm', { count: pendingCount })}
            </button>
          </div>
        )}
        {done && (
          <div className="obs-import__footer">
            <span className="obs-import__summary">{t('structuredImport.summary', { count: createdCount })}</span>
            <button className="obs-import__btn" onClick={onClose}>{t('common.close')}</button>
          </div>
        )}
      </div>
    </div>
  );
}
