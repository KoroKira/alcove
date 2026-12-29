import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api } from '../api/client';
import { REVIEW_QUEUE_CHANGED_EVENT } from '../lib/reviewApi';
import './WeeklyDebrief.scss';

const url = '/api/review/weekly';
type Source = { pad: string; title: string; excerpt: string; status: string };
type Digest = { enabled: false } | {
  enabled: true;
  items: Source[];
  conflicts: Source[][];
  cards: { id: string; question: string; answer: string; source: Source }[];
};

export default function WeeklyDebrief({ onSelectPad }: { onSelectPad: (id: string) => void }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [digest, setDigest] = useState<Digest>();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [page, setPage] = useState(0);

  async function refresh(change?: { enabled: boolean } | { id: string; accept: boolean }) {
    setBusy(true);
    setFailed(false);
    setDigest(undefined);
    try {
      if (change && 'enabled' in change) {
        await api.post(url, { body: change });
        if (!change.enabled) {
          setDigest({ enabled: false });
          return;
        }
      } else if (change) {
        await api.post(url + '/decision', { body: change });
        if (change.accept) window.dispatchEvent(new Event(REVIEW_QUEUE_CHANGED_EVENT));
      }
      setDigest(await api.get<Digest>(url));
      setPage(0);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }

  function cite(s: Source) {
    return <div key={s.pad}>
      <button className="source" onClick={() => onSelectPad(s.pad)}>{s.title || t('weekly.note')}</button>
      {['expired', 'needs_review'].includes(s.status) && <small> · {t(`verification.status.${s.status}`)}</small>}
      <div>{s.excerpt}</div>
    </div>;
  }

  return <section className="weekly-debrief" aria-busy={busy}>
    <button aria-expanded={open} disabled={busy} onClick={() => {
      setOpen(!open);
      if (!open) void refresh();
      else setDigest(undefined);
    }}>{t('weekly.title')} {open ? '−' : '+'}</button>
    {open && <>
      {failed && <p role="alert">{t('weekly.error')} <button onClick={() => refresh()}>{t('consolidation.retry')}</button></p>}
      {digest && <>
        <p>{t('weekly.scope')}</p>
        <button onClick={() => refresh({ enabled: !digest.enabled })}>
          {t(digest.enabled ? 'weekly.disable' : 'weekly.enable')}
        </button>
      </>}
      {digest?.enabled && <>
        <h3>{t('weekly.notes')}</h3>
        {!digest.items.length && <p>{t('weekly.empty')}</p>}
        {digest.items.slice(page * 3, page * 3 + 3).map(cite)}
        {page > 0 && <button onClick={() => setPage(page - 1)}>{t('consolidation.prev')}</button>}
        {digest.items.length > (page + 1) * 3 && <button onClick={() => setPage(page + 1)}>{t('consolidation.next')}</button>}
        {!!digest.conflicts.length && <h3>{t('weekly.compare')}</h3>}
        {digest.conflicts.map(pair => <article key={pair.map(s => s.pad).join('/')}>{pair.map(cite)}</article>)}
        {!!digest.cards.length && <h3>{t('weekly.cards')}</h3>}
        {digest.cards.map(card => <article key={card.id}>
          <strong>{card.question} → {card.answer}</strong>
          {cite(card.source)}
          <button className="accept" onClick={() => refresh({ id: card.id, accept: true })}>{t('weekly.accept')}</button>
          <button onClick={() => refresh({ id: card.id, accept: false })}>{t('weekly.reject')}</button>
        </article>)}
      </>}
    </>}
  </section>;
}
