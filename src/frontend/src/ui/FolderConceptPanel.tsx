/**
 * Folder concept graph (#498): opt-in, folder-scoped layer over the
 * deterministic content concepts (#341/#343). Concepts are computed
 * and shown only once this folder's owner turns the toggle on below;
 * off is the default for every folder, existing or new. Every
 * concept pill is explainable -- clicking it fetches the real
 * passage(s) that make it exist, never a black box -- and can be
 * hidden in one click, persistently, without touching the folder's
 * pads or its (unrelated, always-on) wikilink graph.
 */
import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X, EyeOff, Eye, ArrowUpRight, Loader2 } from 'lucide-react';
import { api, ApiError } from '../api/client';
import { Button, IconButton, Badge, EmptyState } from './primitives';
import './FolderConceptPanel.scss';

interface FolderGraphNode {
  id: string;
  label: string;
  type: string;
  is_scratch: boolean;
  created_at: string | null;
  tags: string[];
}

interface FolderConcept {
  label: string;
  kind: string;
  count: number;
  member_ids: string[];
}

interface FolderGraphResponse {
  folder: string;
  enabled: boolean;
  nodes: FolderGraphNode[];
  edges: { from: string; to: string }[];
  concepts: FolderConcept[];
  hidden: string[];
  truncated: boolean;
  limit: number;
}

interface ConceptPassage {
  pad_id: string;
  pad_title: string;
  excerpt: string;
  position: number;
}

interface ConceptPassagesResponse {
  label: string;
  folder: string;
  passages: ConceptPassage[];
  truncated: boolean;
}

interface Props {
  folder: string;
  onClose: () => void;
  onSelectPad: (id: string) => void;
}

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiError && err.message) return err.message;
  return fallback;
}

export default function FolderConceptPanel({ folder, onClose, onSelectPad }: Props) {
  const { t } = useTranslation();
  const [graph, setGraph] = useState<FolderGraphResponse | null>(null);
  const [error, setError] = useState('');
  const [toggleBusy, setToggleBusy] = useState(false);
  const [showHidden, setShowHidden] = useState(false);
  const [activeLabel, setActiveLabel] = useState<string | null>(null);
  const [passages, setPassages] = useState<Record<string, ConceptPassagesResponse>>({});
  const [passagesLoading, setPassagesLoading] = useState<string | null>(null);
  const [passagesError, setPassagesError] = useState('');

  const load = useCallback(() => {
    setError('');
    api.get<FolderGraphResponse>(`/api/pad/graph/folder?folder=${encodeURIComponent(folder)}`)
      .then(setGraph)
      .catch(err => setError(errorMessage(err, t('folderConcepts.loadError'))));
  }, [folder, t]);

  useEffect(() => { load(); }, [load]);

  const toggleEnabled = async (next: boolean) => {
    setToggleBusy(true);
    setError('');
    try {
      await api.put('/api/users/folders/concept-settings', { body: { folder, enabled: next } });
      load();
    } catch (err) {
      setError(errorMessage(err, t('folderConcepts.toggleError')));
    } finally {
      setToggleBusy(false);
    }
  };

  const openConcept = (label: string) => {
    setActiveLabel(prev => (prev === label ? null : label));
    if (passages[label] || activeLabel === label) return;
    setPassagesLoading(label);
    setPassagesError('');
    api.get<ConceptPassagesResponse>(
      `/api/pad/graph/folder/concepts/passages?folder=${encodeURIComponent(folder)}&label=${encodeURIComponent(label)}`,
    )
      .then(res => setPassages(prev => ({ ...prev, [label]: res })))
      .catch(err => setPassagesError(errorMessage(err, t('folderConcepts.passagesError'))))
      .finally(() => setPassagesLoading(null));
  };

  const setHidden = async (label: string, hidden: boolean) => {
    setError('');
    try {
      await api.put('/api/pad/graph/folder/concepts/hidden', { body: { folder, label, hidden } });
      load();
    } catch (err) {
      setError(errorMessage(err, t('folderConcepts.hideError')));
    }
  };

  return (
    <div className="folder-concepts-overlay" onClick={e => e.target === e.currentTarget && onClose()}>
      <div className="folder-concepts" role="dialog" aria-modal="true" aria-label={t('sidebar.folderConcepts', { folder })}>
        <div className="folder-concepts__header">
          <span className="folder-concepts__title">{t('sidebar.folderConcepts', { folder })}</span>
          <IconButton label={t('common.close')} size="sm" onClick={onClose}><X size={16} /></IconButton>
        </div>
        <p className="folder-concepts__subtitle">{t('folderConcepts.subtitle')}</p>

        <label className="folder-concepts__toggle">
          <input
            type="checkbox"
            checked={graph?.enabled ?? false}
            disabled={toggleBusy || !graph}
            onChange={e => void toggleEnabled(e.target.checked)}
          />
          {t('folderConcepts.optIn')}
        </label>
        <p className="folder-concepts__hint">{t('folderConcepts.optInHint')}</p>

        {error && <p className="folder-concepts__error">{error}</p>}

        {!graph && !error && <p className="folder-concepts__empty">{t('folderConcepts.loading')}</p>}

        {graph && !graph.enabled && (
          <EmptyState
            title={t('folderConcepts.disabledTitle')}
            description={t('folderConcepts.disabledDescription')}
          />
        )}

        {graph && graph.enabled && graph.concepts.length === 0 && (
          <EmptyState
            title={t('folderConcepts.emptyTitle')}
            description={t('folderConcepts.emptyDescription')}
          />
        )}

        {graph && graph.enabled && graph.concepts.length > 0 && (
          <div className="folder-concepts__list">
            <p className="folder-concepts__legend">
              <span className="folder-concepts__dot" aria-hidden="true" />
              {t('folderConcepts.legend')}
            </p>
            {graph.concepts.map(concept => (
              <div key={concept.label} className="folder-concepts__item">
                <div className="folder-concepts__pill-row">
                  <button
                    type="button"
                    className="folder-concepts__pill"
                    aria-expanded={activeLabel === concept.label}
                    onClick={() => openConcept(concept.label)}
                  >
                    <span className="folder-concepts__dot" aria-hidden="true" />
                    {concept.label}
                    <Badge tone="accent">{concept.count}</Badge>
                  </button>
                  <IconButton
                    label={t('folderConcepts.hide', { label: concept.label })}
                    size="sm"
                    onClick={() => void setHidden(concept.label, true)}
                  >
                    <EyeOff size={14} />
                  </IconButton>
                </div>
                {activeLabel === concept.label && (
                  <div className="folder-concepts__passages">
                    {passagesLoading === concept.label && (
                      <p className="folder-concepts__empty">
                        <Loader2 size={14} className="folder-concepts__spin" aria-hidden="true" />
                        {t('folderConcepts.loading')}
                      </p>
                    )}
                    {passagesError && passagesLoading !== concept.label && (
                      <p className="folder-concepts__error">{passagesError}</p>
                    )}
                    {passages[concept.label]?.passages.map((passage, i) => (
                      <button
                        type="button"
                        key={`${passage.pad_id}-${i}`}
                        className="folder-concepts__passage"
                        onClick={() => onSelectPad(passage.pad_id)}
                      >
                        <span className="folder-concepts__passage-excerpt">{passage.excerpt}</span>
                        <span className="folder-concepts__passage-pad">
                          <ArrowUpRight size={12} aria-hidden="true" /> {passage.pad_title}
                        </span>
                      </button>
                    ))}
                    {passages[concept.label]?.passages.length === 0 && (
                      <p className="folder-concepts__empty">{t('folderConcepts.noPassages')}</p>
                    )}
                    {passages[concept.label]?.truncated && (
                      <p className="folder-concepts__truncated">{t('folderConcepts.passagesTruncated')}</p>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}

        {graph && graph.truncated && (
          <p className="folder-concepts__truncated">
            {t('folderConcepts.folderTruncated', { limit: graph.limit })}
          </p>
        )}

        {graph && graph.hidden.length > 0 && (
          <div className="folder-concepts__hidden-section">
            <Button variant="ghost" size="sm" onClick={() => setShowHidden(v => !v)}>
              {t('folderConcepts.hiddenToggle', { count: graph.hidden.length })}
            </Button>
            {showHidden && (
              <ul className="folder-concepts__hidden-list">
                {graph.hidden.map(label => (
                  <li key={label} className="folder-concepts__hidden-row">
                    <span>{label}</span>
                    <IconButton
                      label={t('folderConcepts.unhide', { label })}
                      size="sm"
                      onClick={() => void setHidden(label, false)}
                    >
                      <Eye size={14} />
                    </IconButton>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
