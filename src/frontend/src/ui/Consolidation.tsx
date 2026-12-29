import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api } from '../api/client';

const endpoint = '/api/pad/consolidation';
const actions = ['merge', 'archive', 'keep', 'ignore'] as const;
type Action = typeof actions[number] | 'reopen';
type Pair = { a: string; b: string; titles: string[] };
type Entry = Pair & { id: string; current: boolean; actor: string; at: string; action: Action };
type Queue = {
  items: (Pair & { same: boolean; score: number | null })[];
  journal: Entry[];
  more: boolean;
  older: boolean;
};
type Request = { a: string; b: string; action: Action; event?: string };
type Preview = {
  before: string; other: string; after: string; titles: string[];
  archive: boolean; restore: boolean; conflict: boolean; revision: string;
};

export default function Consolidation() {
  const { t } = useTranslation();
  const [page, setPage] = useState(0);
  const [history, setHistory] = useState(0);
  const [refresh, reload] = useState(0);
  const [queue, setQueue] = useState<Queue>();
  const [preview, setPreview] = useState<{ request: Request; diff: Preview }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);

  useEffect(() => {
    let active = true;
    setQueue(undefined);
    setError(false);
    api.get<Queue>(`${endpoint}?page=${page}&history=${history}`)
      .then(q => { if (active) setQueue(q); })
      .catch(() => { if (active) setError(true); });
    return () => { active = false; };
  }, [page, history, refresh]);

  async function review(request: Request, revision?: string) {
    setBusy(true);
    setError(false);
    try {
      if (revision) {
        await api.post(endpoint, { body: { ...request, revision, confirm: true } });
        setPreview(undefined);
        setPage(0);
        setHistory(0);
        reload(n => n + 1);
      } else {
        const diff = await api.post<Preview>(endpoint, { body: request });
        setPreview({ request, diff });
      }
    } catch {
      setError(true);
      setPreview(undefined);
    } finally {
      setBusy(false);
    }
  }

  const pager = (index: number, more: boolean, change: (n: number) => void) => (
    <div>
      {index > 0 && <button onClick={() => change(index - 1)}>{t('consolidation.prev')}</button>}
      {more && <button onClick={() => change(index + 1)}>{t('consolidation.next')}</button>}
    </div>
  );
  const diff = preview?.diff;
  return <fieldset className="consolidation" disabled={busy}>
    <h2>{t('consolidation.title')}</h2>
    {error && <p role="alert">{t('consolidation.error')} <button onClick={() => reload(n => n + 1)}>{t('consolidation.retry')}</button></p>}
    {preview && diff ? <>
      <strong>{t(`consolidation.${preview.request.action}`)}</strong>
      {diff.conflict && <p role="alert">{t('consolidation.conflict')}</p>}
      <p>{t('consolidation.before')} · {diff.titles[0]}</p><pre>{diff.before}</pre>
      <p>{diff.titles[1]}</p><pre>{diff.other}</pre>
      <p>{t('consolidation.after')} · {diff.titles[0]}</p><pre>{diff.after}</pre>
      <p>{diff.titles[1]} · {t(diff.archive ? 'consolidation.archived' : diff.restore ? 'consolidation.restored' : 'consolidation.unchanged')}</p>
      <button onClick={() => setPreview(undefined)}>{t('consolidation.cancel')}</button>
      <button className="apply" onClick={() => review(preview.request, diff.revision)}>{t('consolidation.confirm')}</button>
    </> : queue ? <>
      <p>{t('consolidation.scope')}</p>
      {!queue.items.length && <p>{t('consolidation.empty')}</p>}
      {queue.items.map(({ a, b, titles, same, score }) => <article key={a + b}>
        <strong>{titles.join(' ← ')}</strong>
        <p>{same ? t('libraryHealth.sameTitle') : t('libraryHealth.nearDuplicate', { score: Math.round((score ?? 0) * 100) })}</p>
        {actions.map(action => <button key={action} onClick={() => review({ a, b, action })}>{t(`consolidation.${action}`)}</button>)}
      </article>)}
      {pager(page, queue.more, setPage)}
      <h2>{t('consolidation.log')}</h2>
      {queue.journal.map(e => <article key={e.id}>
        <strong>{t(`consolidation.${e.action}`)} · {e.titles.join(' ← ')}</strong>
        <p title={e.actor}>{t('consolidation.me')} · {new Date(e.at).toLocaleString()}</p>
        {e.current && e.action !== 'reopen' && <button onClick={() => review({ a: e.a, b: e.b, event: e.id, action: 'reopen' })}>{t('consolidation.reopen')}</button>}
      </article>)}
      {pager(history, queue.older, setHistory)}
    </> : !error && t('libraryHealth.loading')}
  </fieldset>;
}
