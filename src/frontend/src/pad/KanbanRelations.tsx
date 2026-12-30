import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import { apiFetch } from '../api/client';
import { Button, IconButton } from '../ui/primitives';
import type { KanbanColumn } from './KanbanPad';

type Kind = 'blocked_by' | 'blocks' | 'related';
interface Relation { id: string; card: string; kind: Kind; title: string }
interface State {
  byCard: Map<string, Relation[]>;
  busy: boolean;
  failed: boolean;
  change: (card: string, kind: Kind, target: string, remove?: string) => Promise<void>;
}
const Context = createContext<State | null>(null);

export function RelationsProvider({ padId, children }: { padId: string; children: ReactNode }) {
  const url = `/api/pad/${padId}/relations`;
  const [available, setAvailable] = useState(true);
  const [rows, setRows] = useState<Relation[]>([]);
  const [busy, setBusy] = useState(true);
  const [failed, setFailed] = useState(false);
  const byCard = useMemo(() => {
    const index = new Map<string, Relation[]>();
    for (const row of rows) index.set(row.card, [...index.get(row.card) ?? [], row]);
    return index;
  }, [rows]);

  async function load() {
    const response = await apiFetch(url);
    if (response.status === 503) {
      setAvailable(false);
      return;
    }
    if (!response.ok) throw new Error();
    const data = await response.json();
    if (!Array.isArray(data)) throw new Error();
    setRows(data);
  }

  useEffect(() => {
    void load().catch(() => setFailed(true)).finally(() => setBusy(false));
  }, [url]);

  async function change(card: string, kind: Kind, target: string, remove?: string) {
    setBusy(true);
    setFailed(false);
    try {
      const response = remove
        ? await apiFetch(`${url}/${remove}`, { method: 'DELETE' })
        : await apiFetch(url, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            source_card: kind === 'blocks' ? target : card,
            target: padId, target_card: kind === 'blocks' ? card : target,
            kind: kind === 'blocks' ? 'blocked_by' : kind,
          }),
        });
      if (!response.ok) throw new Error();
      await load();
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }

  return <Context.Provider value={available ? { byCard, busy, failed, change } : null}>{children}</Context.Provider>;
}

export function BlockedBadge({ card }: { card: string }) {
  const { t } = useTranslation();
  const count = useContext(Context)?.byCard.get(card)?.filter(r => r.kind === 'blocked_by').length;
  return count ? <span className="kanban-blocked">{t('kanban.blocked_by')} · {count}</span> : null;
}

export function RelationEditor({ card, columns }: { card: string; columns: KanbanColumn[] }) {
  const { t } = useTranslation();
  const state = useContext(Context);
  const [kind, setKind] = useState<Kind>('blocked_by');
  const [target, setTarget] = useState('');
  if (!state) return null;
  return (
    <div className="card-modal__section kanban-relations">
      <div className="card-modal__section-label">{t('kanban.relations')}</div>
      {state.byCard.get(card)?.map(row => (
        <div className="kanban-relations__row" key={row.id}>
          <span>{t(`kanban.${row.kind}`)} · {row.title || t('kanban.untitled')}</span>
          <IconButton label={t('kanban.unlink', { title: row.title })} disabled={state.busy}
            onClick={() => void state.change(card, kind, target, row.id)}><X size={16} /></IconButton>
        </div>
      ))}
      <select className="card-modal__column-select" aria-label={t('kanban.relations')}
        value={kind} onChange={e => setKind(e.target.value as Kind)}>
        {(['blocked_by', 'blocks', 'related'] as const).map(k =>
          <option value={k} key={k}>{t(`kanban.${k}`)}</option>)}
      </select>
      <div className="kanban-relations__row">
        <select className="card-modal__column-select" aria-label={t('kanban.linkCard')}
          value={target} onChange={e => setTarget(e.target.value)}>
          <option value="">{t('kanban.linkCard')}</option>
          {columns.map(col => <optgroup key={col.id} label={col.title}>
            {col.cards.filter(c => c.id !== card).map(c =>
              <option value={c.id} key={c.id}>{c.title || t('kanban.untitled')}</option>)}
          </optgroup>)}
        </select>
        <Button size="sm" disabled={!target || state.busy}
          onClick={() => void state.change(card, kind, target)}>{t('kanban.add')}</Button>
      </div>
      {state.failed && <div role="alert">{t('kanban.relationError')}</div>}
    </div>
  );
}
