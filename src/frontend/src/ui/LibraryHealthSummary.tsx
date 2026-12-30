/**
 * Library health summary (#530): read-only counters from
 * GET /api/pad/library-health (owner-only, bounded server-side).
 * Nothing here merges, moves or deletes anything.
 */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api } from '../api/client';

export interface HealthSummary {
  limit: number;
  pads: number;
  folders: number;
  unfiled: number;
  untagged: number;
  duplicate_tags: { groups_total: number; groups: { key: string; pad_count: number; tags: { tag: string; count: number }[] }[]; truncated: boolean };
  duplicate_titles: { groups: { title: string; count: number }[]; truncated: boolean };
  expired_verifications: { total: number; items: { pad_id: string; title: string; expired_at: string | null }[]; truncated: boolean };
  top_folders: { items: { folder: string; count: number }[]; truncated: boolean };
}

interface Props { onSelectPad?: (id: string) => void }

export default function LibraryHealthSummary({ onSelectPad }: Props) {
  const { t } = useTranslation();
  const [data, setData] = useState<HealthSummary | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api.get<HealthSummary>('/api/pad/library-health')
      .then(d => { if (!cancelled) setData(d); })
      .catch(() => { if (!cancelled) setError(true); });
    return () => { cancelled = true; };
  }, []);

  if (error) return <p className="library-health__error" role="alert">{t('libraryHealth.healthError')}</p>;
  if (!data) return <p className="library-health__empty">{t('libraryHealth.healthLoading')}</p>;

  const stats: [string, number][] = [
    ['healthPads', data.pads], ['healthFolders', data.folders],
    ['healthUnfiled', data.unfiled], ['healthUntagged', data.untagged],
    ['healthExpired', data.expired_verifications.total],
  ];
  const more = <p className="library-health__empty">{t('libraryHealth.healthMore', { count: data.limit })}</p>;

  return (
    <section className="library-health__summary" aria-label={t('libraryHealth.healthTitle')}>
      <h2>{t('libraryHealth.healthTitle')}</h2>
      <dl className="library-health__stats">
        {stats.map(([key, value]) => (
          <div key={key} className="library-health__stat">
            <dt>{t(`libraryHealth.${key}`)}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>

      {data.duplicate_tags.groups_total > 0 && (
        <>
          <h3>{t('libraryHealth.healthDupTags')} · {data.duplicate_tags.groups_total}</h3>
          <ul className="library-health__list">
            {data.duplicate_tags.groups.map(g => (
              <li key={g.key} className="library-health__item">
                {g.tags.map(x => <span key={x.tag} className="library-health__reason">{x.tag} · {x.count}</span>)}
              </li>
            ))}
          </ul>
          {data.duplicate_tags.truncated && more}
        </>
      )}

      {data.duplicate_titles.groups.length > 0 && (
        <>
          <h3>{t('libraryHealth.healthDupTitles')}</h3>
          <ul className="library-health__list">
            {data.duplicate_titles.groups.map(g => (
              <li key={g.title} className="library-health__item">
                <span>{g.title}</span><span className="library-health__reason">{t('libraryHealth.healthPadCount', { count: g.count })}</span>
              </li>
            ))}
          </ul>
          {data.duplicate_titles.truncated && more}
        </>
      )}

      {data.expired_verifications.items.length > 0 && (
        <>
          <h3>{t('libraryHealth.healthExpired')}</h3>
          <ul className="library-health__list">
            {data.expired_verifications.items.map(p => (
              <li key={p.pad_id} className="library-health__item">
                {onSelectPad
                  ? <button onClick={() => onSelectPad(p.pad_id)}>{p.title}</button>
                  : <span>{p.title}</span>}
              </li>
            ))}
          </ul>
          {data.expired_verifications.truncated && more}
        </>
      )}

      {data.top_folders.items.length > 0 && (
        <>
          <h3>{t('libraryHealth.healthTopFolders')}</h3>
          <ul className="library-health__list">
            {data.top_folders.items.map(f => (
              <li key={f.folder} className="library-health__item">
                <span>{f.folder}</span><span className="library-health__reason">{t('libraryHealth.healthPadCount', { count: f.count })}</span>
              </li>
            ))}
          </ul>
          {data.top_folders.truncated && more}
        </>
      )}
    </section>
  );
}
