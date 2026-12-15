import React, { useState, useRef, useEffect, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { Trash2, Download, CheckCircle, XCircle, AlertCircle, Loader, RefreshCw } from 'lucide-react';
import type { OllamaModel } from '../hooks/useOllama';
import './ModelManager.scss';
import { apiFetch } from '../api/client';
import { useConfirm } from './primitives';

/* ───────────────── Catalogue ───────────────── */

interface CatalogEntry {
  id: string;
  name: string;
  params: string;
  category: string;
  badgeKey: string;
  badgeColor: string;
  ram: string;
  dlSize: string;
  descKey: string;
}

const CATALOG: CatalogEntry[] = [
  /* ─── Distillés (vedettes) ─── */
  {
    id: 'deepseek-r1:1.5b', name: 'DeepSeek-R1', params: '1.5B',
    category: 'distilled', badgeKey: 'models.badgeDistilled', badgeColor: '#cba6f7',
    ram: '~1.5 GB', dlSize: '1.1 GB',
    descKey: 'models.descDeepseekR1_1_5b',
  },
  {
    id: 'deepseek-r1:7b', name: 'DeepSeek-R1', params: '7B',
    category: 'distilled', badgeKey: 'models.badgeDistilled', badgeColor: '#cba6f7',
    ram: '~5 GB', dlSize: '4.7 GB',
    descKey: 'models.descDeepseekR1_7b',
  },
  {
    id: 'deepseek-r1:8b', name: 'DeepSeek-R1', params: '8B',
    category: 'distilled', badgeKey: 'models.badgeDistilled', badgeColor: '#cba6f7',
    ram: '~6 GB', dlSize: '4.9 GB',
    descKey: 'models.descDeepseekR1_8b',
  },
  {
    id: 'phi4', name: 'Phi 4', params: '14B',
    category: 'distilled', badgeKey: 'models.badgeMicrosoft', badgeColor: '#89b4fa',
    ram: '~10 GB', dlSize: '9.1 GB',
    descKey: 'models.descPhi4',
  },
  {
    id: 'phi4-mini', name: 'Phi 4 Mini', params: '3.8B',
    category: 'distilled', badgeKey: 'models.badgeMicrosoft', badgeColor: '#89b4fa',
    ram: '~3 GB', dlSize: '2.5 GB',
    descKey: 'models.descPhi4Mini',
  },

  /* ─── Ultra-légers ─── */
  {
    id: 'gemma3:1b', name: 'Gemma 3', params: '1B',
    category: 'light', badgeKey: 'models.badgeUltraLight', badgeColor: '#89dceb',
    ram: '~1 GB', dlSize: '815 MB',
    descKey: 'models.descGemma3_1b',
  },
  {
    id: 'llama3.2:1b', name: 'Llama 3.2', params: '1B',
    category: 'light', badgeKey: 'models.badgeUltraLight', badgeColor: '#89dceb',
    ram: '~1.5 GB', dlSize: '1.3 GB',
    descKey: 'models.descLlama32_1b',
  },
  {
    id: 'gemma3:4b', name: 'Gemma 3', params: '4B',
    category: 'light', badgeKey: 'models.badgeCompact', badgeColor: '#a6e3a1',
    ram: '~3 GB', dlSize: '2.5 GB',
    descKey: 'models.descGemma3_4b',
  },
  {
    id: 'gemma2:2b', name: 'Gemma 2', params: '2B',
    category: 'light', badgeKey: 'models.badgeCompact', badgeColor: '#a6e3a1',
    ram: '~2 GB', dlSize: '1.6 GB',
    descKey: 'models.descGemma2_2b',
  },

  /* ─── Équilibrés ─── */
  {
    id: 'llama3.2', name: 'Llama 3.2', params: '3B',
    category: 'balanced', badgeKey: 'models.badgeRecommended', badgeColor: '#f9e2af',
    ram: '~3 GB', dlSize: '2.0 GB',
    descKey: 'models.descLlama32_3b',
  },
  {
    id: 'qwen2.5:3b', name: 'Qwen 2.5', params: '3B',
    category: 'balanced', badgeKey: 'models.badgeFrEn', badgeColor: '#cba6f7',
    ram: '~2.5 GB', dlSize: '2.0 GB',
    descKey: 'models.descQwen25_3b',
  },
  {
    id: 'mistral', name: 'Mistral', params: '7B',
    category: 'balanced', badgeKey: 'models.badgeMistralAi', badgeColor: '#f9e2af',
    ram: '~5 GB', dlSize: '4.1 GB',
    descKey: 'models.descMistral7b',
  },
  {
    id: 'qwen2.5', name: 'Qwen 2.5', params: '7B',
    category: 'balanced', badgeKey: 'models.badgeFrEn', badgeColor: '#cba6f7',
    ram: '~6 GB', dlSize: '4.7 GB',
    descKey: 'models.descQwen25_7b',
  },
  {
    id: 'llama3.1:8b', name: 'Llama 3.1', params: '8B',
    category: 'balanced', badgeKey: 'models.badgePerformant', badgeColor: '#f38ba8',
    ram: '~7 GB', dlSize: '4.7 GB',
    descKey: 'models.descLlama31_8b',
  },

  /* ─── Code ─── */
  {
    id: 'qwen2.5-coder:7b', name: 'Qwen 2.5 Coder', params: '7B',
    category: 'code', badgeKey: 'models.badgeCode', badgeColor: '#a6e3a1',
    ram: '~6 GB', dlSize: '4.7 GB',
    descKey: 'models.descQwenCoder7b',
  },
  {
    id: 'qwen2.5-coder:1.5b', name: 'Qwen 2.5 Coder', params: '1.5B',
    category: 'code', badgeKey: 'models.badgeCodeLight', badgeColor: '#a6e3a1',
    ram: '~1.5 GB', dlSize: '1.0 GB',
    descKey: 'models.descQwenCoder1_5b',
  },

  /* ─── Puissants ─── */
  {
    id: 'gemma3:12b', name: 'Gemma 3', params: '12B',
    category: 'powerful', badgeKey: 'models.badgeHighEnd', badgeColor: '#f38ba8',
    ram: '~10 GB', dlSize: '8.1 GB',
    descKey: 'models.descGemma3_12b',
  },
  {
    id: 'mistral-small', name: 'Mistral Small', params: '22B',
    category: 'powerful', badgeKey: 'models.badgeExpert', badgeColor: '#f38ba8',
    ram: '~14 GB', dlSize: '12 GB',
    descKey: 'models.descMistralSmall',
  },
];

const CATEGORIES: { id: string; labelKey: string }[] = [
  { id: 'all', labelKey: 'models.catAll' },
  { id: 'distilled', labelKey: 'models.catDistilled' },
  { id: 'light', labelKey: 'models.catLight' },
  { id: 'balanced', labelKey: 'models.catBalanced' },
  { id: 'code', labelKey: 'models.catCode' },
  { id: 'powerful', labelKey: 'models.catPowerful' },
];

/* ───────────────── Utils ───────────────── */

function fmtBytes(b: number): string {
  if (!b) return '?';
  const gb = b / 1e9;
  return gb >= 1 ? `${gb.toFixed(1)} GB` : `${(b / 1e6).toFixed(0)} MB`;
}

interface LogLine { kind: string; msg: string }

/* ───────────────── Component ───────────────── */

interface Props {
  installedModels: OllamaModel[];
  onModelsChanged: () => void;
  onRefresh: () => void;
}

export default function ModelManager({ installedModels, onModelsChanged, onRefresh }: Props) {
  const { t } = useTranslation();
  const confirm = useConfirm();
  const [tab, setTab] = useState<'installed' | 'catalog'>('installed');
  const [catFilter, setCatFilter] = useState('all');
  const [pulling, setPulling] = useState<string | null>(null);
  const [pullLogs, setPullLogs] = useState<LogLine[]>([]);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const logRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [pullLogs]);

  const installedNames = installedModels.map(m => m.name);

  const handleDelete = async (name: string) => {
    if (!(await confirm({ title: t('models.deleteTitle'), message: t('models.deleteConfirm', { name }), danger: true }))) return;
    setDeleting(name);
    setDeleteError(null);
    try {
      const resp = await apiFetch('/api/ai/models', {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name }),
      });
      if (!resp.ok) {
        const data = await resp.json().catch(() => ({}));
        setDeleteError(data.detail ?? t('models.errorStatus', { status: resp.status }));
        return;
      }
      const data = await resp.json();
      if (!data.ok) {
        setDeleteError(t('models.deleteRefused'));
        return;
      }
      onRefresh();
    } catch (e: unknown) {
      setDeleteError((e as Error).message ?? t('models.networkError'));
    } finally {
      setDeleting(null);
    }
  };

  const handlePull = useCallback(async (modelId: string) => {
    setPulling(modelId);
    setPullLogs([]);

    try {
      const resp = await apiFetch('/api/ai/pull', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: modelId }),
      });

      const reader = resp.body!.getReader();
      const decoder = new TextDecoder();
      let buf = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split('\n');
        buf = lines.pop() ?? '';
        for (const line of lines) {
          if (!line.startsWith('data: ')) continue;
          const payload = line.slice(6);
          if (payload === '[DONE]') break;
          try {
            const evt: LogLine = JSON.parse(payload);
            if (evt.kind === 'done') {
              onRefresh();
            } else {
              setPullLogs(prev => {
                // Replace last log if same prefix (progress update)
                const last = prev[prev.length - 1];
                if (last && last.kind === evt.kind && last.kind === 'log') {
                  return [...prev.slice(0, -1), evt];
                }
                return [...prev, evt];
              });
            }
          } catch { /* skip */ }
        }
      }
    } finally {
      setPulling(null);
    }
  }, [onModelsChanged]);

  const visibleCatalog = catFilter === 'all'
    ? CATALOG
    : CATALOG.filter(m => m.category === catFilter);

  return (
    <div className="model-mgr">
      {/* Tab bar */}
      <div className="model-mgr__tabs">
        <button
          className={`model-mgr__tab${tab === 'installed' ? ' model-mgr__tab--active' : ''}`}
          onClick={() => setTab('installed')}
        >
          {t('models.installedTab', { count: installedModels.length })}
        </button>
        <button
          className={`model-mgr__tab${tab === 'catalog' ? ' model-mgr__tab--active' : ''}`}
          onClick={() => setTab('catalog')}
        >
          {t('models.catalogTab')}
        </button>
      </div>

      {/* ── Installed tab ── */}
      {tab === 'installed' && (
        <div className="model-mgr__installed">
          {deleteError && (
            <div className="model-mgr__error">
              <XCircle size={12} /> {deleteError}
            </div>
          )}
          {installedModels.length === 0 ? (
            <div className="model-mgr__empty">{t('models.noneInstalled')}</div>
          ) : (
            installedModels.map(m => (
              <div key={m.name} className="model-mgr__installed-row">
                <div className="model-mgr__installed-info">
                  <span className="model-mgr__installed-name">{m.name}</span>
                  <span className="model-mgr__installed-size">{fmtBytes(m.size)}</span>
                </div>
                <button
                  className="model-mgr__delete-btn"
                  onClick={() => handleDelete(m.name)}
                  disabled={deleting === m.name}
                  title={t('models.deleteTitle')}
                >
                  {deleting === m.name
                    ? <Loader size={13} className="model-mgr__spin" />
                    : <Trash2 size={13} />
                  }
                </button>
              </div>
            ))
          )}
        </div>
      )}

      {/* ── Catalog tab ── */}
      {tab === 'catalog' && (
        <div className="model-mgr__catalog">
          {/* Category filters */}
          <div className="model-mgr__filters">
            {CATEGORIES.map(c => (
              <button
                key={c.id}
                className={`model-mgr__filter${catFilter === c.id ? ' model-mgr__filter--active' : ''}`}
                onClick={() => setCatFilter(c.id)}
              >
                {t(c.labelKey)}
              </button>
            ))}
          </div>

          {/* Model cards */}
          <div className="model-mgr__entries">
            {visibleCatalog.map(m => {
              const installed = installedNames.includes(m.id);
              const isPulling = pulling === m.id;
              return (
                <div key={m.id} className={`model-mgr__entry${installed ? ' model-mgr__entry--installed' : ''}`}>
                  <div className="model-mgr__entry-top">
                    <div className="model-mgr__entry-title">
                      <span className="model-mgr__entry-name">{m.name}</span>
                      <span className="model-mgr__entry-params">{m.params}</span>
                    </div>
                    <span className="model-mgr__entry-badge" style={{ color: m.badgeColor }}>
                      {t(m.badgeKey)}
                    </span>
                  </div>
                  <div className="model-mgr__entry-meta">
                    <span>{t('models.ram', { size: m.ram })}</span>
                    <span>·</span>
                    <span>{t('models.toDownload', { size: m.dlSize })}</span>
                  </div>
                  <div className="model-mgr__entry-desc">{t(m.descKey)}</div>
                  <div className="model-mgr__entry-actions">
                    {installed ? (
                      <span className="model-mgr__installed-chip">
                        <CheckCircle size={11} /> {t('models.installed')}
                      </span>
                    ) : (
                      <button
                        className="model-mgr__pull-btn"
                        onClick={() => handlePull(m.id)}
                        disabled={pulling !== null}
                      >
                        {isPulling
                          ? <><Loader size={11} className="model-mgr__spin" /> {t('models.downloading')}</>
                          : <><Download size={11} /> {t('models.install')}</>
                        }
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>

          {/* Pull progress */}
          {pullLogs.length > 0 && (
            <div className="model-mgr__pull-log" ref={logRef}>
              {pullLogs.map((l, i) => (
                <div key={i} className={`model-mgr__pull-line model-mgr__pull-line--${l.kind}`}>
                  {l.kind === 'success' && <CheckCircle size={10} />}
                  {l.kind === 'error' && <XCircle size={10} />}
                  {l.kind === 'warn' && <AlertCircle size={10} />}
                  <span>{l.msg}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
