import React, { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { apiRequest } from '../api/client';
import type { TextAnchor } from '../lib/commentAnchors';
import { markdownCitation, type Highlight } from '../lib/highlights';

interface Props {
  padId: string;
  draft: TextAnchor | null;
  orphans: string[];
  changed: (created: boolean) => void;
  locate: (id: string) => void;
  focusId?: string | undefined;
}

export default function Highlights({ padId, draft, orphans, changed, locate, focusId }: Props) {
  const { t } = useTranslation();
  const [comment, setComment] = useState('');
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(0);
  const [version, setVersion] = useState(0);
  const [result, setResult] = useState<{ items: Highlight[]; more: boolean }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [copied, setCopied] = useState('');
  const path = `/api/pad/${padId}/highlights`;
  useEffect(() => {
    let active = true;
    setResult(undefined);
    setError(false);
    const timer = setTimeout(async () => {
      try {
        const data = query.trim()
          ? await apiRequest<{ items: Highlight[]; more: boolean }>(
            `/api/pad/highlights/search?q=${encodeURIComponent(query.trim())}&page=${page}`)
          : { items: await apiRequest<Highlight[]>(path), more: false };
        if (active) setResult(data);
      } catch { if (active) setError(true); }
    }, query ? 250 : 0);
    return () => { active = false; clearTimeout(timer); };
  }, [path, query, page, version]);

  useEffect(() => {
    if (focusId && result) document.getElementById('highlight-' + focusId)?.scrollIntoView?.({ block: 'center' });
  }, [focusId, result]);

  async function mutate(row?: Highlight) {
    setBusy(true);
    try {
      if (row) await apiRequest(`/api/pad/${row.pad_id}/highlights/${row.id}`, { method: 'DELETE' });
      else {
        await apiRequest(path, { method: 'POST', body: { ...draft, comment } });
        setComment('');
        setQuery('');
      }
      setPage(0);
      setVersion(v => v + 1);
      changed(!row);
    } catch { setError(true); }
    finally { setBusy(false); }
  }

  return <div className="comments-panel__scroll highlights">
    {draft && <article>
      <blockquote>{draft.quote}</blockquote>
      <textarea maxLength={1000} aria-label={t('highlights.note')} placeholder={t('highlights.note')}
        value={comment} onChange={event => setComment(event.target.value)} />
      <button disabled={busy} onClick={() => void mutate()}>{t('highlights.add')}</button>
    </article>}
    <input type="search" maxLength={120} aria-label={t('highlights.search')} placeholder={t('highlights.search')}
      value={query} onChange={event => { setQuery(event.target.value); setPage(0); }} />
    {error && <p role="alert">{t('highlights.error')}</p>}
    {!result && !error && <p>{t('comments.loading')}</p>}
    {result?.items.length === 0 && <p>{t('highlights.empty')}</p>}
    {result?.items.map(row => {
      const local = row.pad_id === padId;
      const orphan = local && orphans.includes(row.id);
      return <article key={row.id} id={'highlight-' + row.id}>
        <a href={'/pad/' + row.pad_id}>{row.title || t('highlights.open')}</a>
        <blockquote>{row.quote}</blockquote>
        {row.comment && <p>{row.comment}</p>}
        {orphan && <p>{t('comments.anchorOrphan')}</p>}
        {local && !orphan && <button onClick={() => locate(row.id)}>{t('comments.anchorLocate')}</button>}
        <button onClick={async () => {
          try { await navigator.clipboard.writeText(markdownCitation(row)); setCopied(row.id); }
          catch { setError(true); }
        }}>{t(copied === row.id ? 'highlights.copied' : 'highlights.copy')}</button>
        {row.mine && <button disabled={busy} onClick={() => void mutate(row)}>{t('highlights.remove')}</button>}
      </article>;
    })}
    {page > 0 && <button onClick={() => setPage(page - 1)}>{t('highlights.prev')}</button>}
    {result?.more && <button onClick={() => setPage(page + 1)}>{t('highlights.next')}</button>}
  </div>;
}
