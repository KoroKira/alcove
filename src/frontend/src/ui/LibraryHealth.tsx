/**
 * Library hygiene (#122): probable duplicates and cluster suggestions.
 * Suggestions only — opening a pad, or moving a cluster into its
 * suggested folder, always takes an explicit click; nothing is merged
 * or deleted from here.
 */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X, Copy, FolderPlus, Check } from 'lucide-react';
import { api } from '../api/client';
import Consolidation from './Consolidation';
import LibraryHealthSummary from './LibraryHealthSummary';
import './LibraryHealth.scss';

interface PadSummary {
  pad_id: string;
  title: string;
  folder: string | null;
  tags: string[];
  source_url: string | null;
}

interface Duplicate {
  a: PadSummary;
  b: PadSummary;
  reason: 'same_source' | 'same_title' | 'near_duplicate';
  score: number | null;
}

interface Cluster {
  suggested_folder: string;
  shared_tags: string[];
  pads: PadSummary[];
}

interface Props {
  onClose: () => void;
  onSelectPad: (id: string) => void;
}

export default function LibraryHealth({ onClose, onSelectPad }: Props) {
  const { t } = useTranslation();
  const [legacy, setLegacy] = useState(false);
  const [duplicates, setDuplicates] = useState<Duplicate[] | null>(null);
  const [clusters, setClusters] = useState<Cluster[] | null>(null);
  const [error, setError] = useState('');
  const [moved, setMoved] = useState<Set<string>>(new Set());

  useEffect(() => {
    if (!legacy) return;
    let cancelled = false;
    Promise.all([
      api.get<{ duplicates: Duplicate[] }>('/api/pad/duplicates'),
      api.get<{ clusters: Cluster[] }>('/api/pad/cluster-suggestions'),
    ])
      .then(([d, c]) => {
        if (cancelled) return;
        setDuplicates(d.duplicates ?? []);
        setClusters(c.clusters ?? []);
      })
      .catch(() => { if (!cancelled) setError(t('libraryHealth.loadError')); });
    return () => { cancelled = true; };
  }, [t, legacy]);

  const open = (id: string) => { onSelectPad(id); onClose(); };

  const moveCluster = async (cluster: Cluster) => {
    try {
      await Promise.all(cluster.pads.map(pad =>
        api.put(`/api/pad/${pad.pad_id}/folder`, {
          body: { folder: cluster.suggested_folder },
        }),
      ));
      setMoved(prev => new Set(prev).add(cluster.suggested_folder));
    } catch {
      setError(t('libraryHealth.moveError'));
    }
  };

  const reasonLabel = (d: Duplicate) =>
    d.reason === 'same_source' ? t('libraryHealth.sameSource')
      : d.reason === 'same_title' ? t('libraryHealth.sameTitle')
        : t('libraryHealth.nearDuplicate', { score: Math.round((d.score ?? 0) * 100) });

  return (
    <div className="library-health-overlay" onClick={e => e.target === e.currentTarget && onClose()}>
      <div className="library-health" role="dialog" aria-modal="true" aria-label={t('libraryHealth.title')}>
        <div className="library-health__header">
          <span className="library-health__title"><Copy size={16} /> {t('libraryHealth.title')}</span>
          <button className="library-health__close" onClick={onClose} aria-label={t('common.close')}><X size={16} /></button>
        </div>

        <LibraryHealthSummary onSelectPad={open} />

        <button className="consolidation-switch" onClick={() => setLegacy(!legacy)}>
          {t(legacy ? 'consolidation.title' : 'consolidation.all')}
        </button>
        {!legacy ? <Consolidation /> : <>
        {error && <p className="library-health__error">{error}</p>}
        {duplicates === null && !error && <p className="library-health__empty">{t('libraryHealth.loading')}</p>}

        {duplicates !== null && (
          <>
            <h2>{t('libraryHealth.duplicatesTitle')}</h2>
            {duplicates.length === 0
              ? <p className="library-health__empty">{t('libraryHealth.noDuplicates')}</p>
              : (
                <ul className="library-health__list">
                  {duplicates.map(d => (
                    <li key={`${d.a.pad_id}-${d.b.pad_id}`} className="library-health__item">
                      <span className="library-health__reason">{reasonLabel(d)}</span>
                      <button onClick={() => open(d.a.pad_id)}>{d.a.title}</button>
                      <span className="library-health__vs">↔</span>
                      <button onClick={() => open(d.b.pad_id)}>{d.b.title}</button>
                    </li>
                  ))}
                </ul>
              )}

            <h2>{t('libraryHealth.clustersTitle')}</h2>
            {(clusters ?? []).length === 0
              ? <p className="library-health__empty">{t('libraryHealth.noClusters')}</p>
              : (
                <ul className="library-health__list">
                  {(clusters ?? []).map(cluster => (
                    <li key={cluster.suggested_folder} className="library-health__cluster">
                      <div className="library-health__cluster-head">
                        <strong>{cluster.suggested_folder}</strong>
                        <span>{t('libraryHealth.clusterCount', { count: cluster.pads.length })}</span>
                        {moved.has(cluster.suggested_folder)
                          ? <span className="library-health__moved"><Check size={13} /> {t('libraryHealth.moved')}</span>
                          : (
                            <button className="library-health__move" onClick={() => moveCluster(cluster)}>
                              <FolderPlus size={13} /> {t('libraryHealth.moveToFolder', { folder: cluster.suggested_folder })}
                            </button>
                          )}
                      </div>
                      <div className="library-health__cluster-pads">
                        {cluster.pads.map(pad => (
                          <button key={pad.pad_id} onClick={() => open(pad.pad_id)}>{pad.title}</button>
                        ))}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
          </>
        )}
        </>}
      </div>
    </div>
  );
}
