import React, { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api, ApiError } from '../api/client';
import './Webhooks.scss';

const PAD_EVENTS = ['pad.created', 'pad.updated', 'pad.deleted', 'pad.shared'] as const;
type PadEvent = (typeof PAD_EVENTS)[number];

interface Webhook {
  id: string;
  name: string;
  url: string;
  events: string[];
  active: boolean;
  consecutive_failures: number;
  last_status: number | null;
}

interface Delivery {
  id: string;
  event: string;
  status: string;
  attempts: number;
  response_status: number | null;
  error: string | null;
  created_at: string;
}

async function withFallback<T>(promise: Promise<T>, fallback: string): Promise<T> {
  try {
    return await promise;
  } catch (cause) {
    if (cause instanceof ApiError && typeof cause.detail === 'string') throw new Error(cause.detail);
    if (cause instanceof DOMException && cause.name === 'AbortError') throw cause;
    throw new Error(fallback);
  }
}

export default function Webhooks() {
  const { t, i18n } = useTranslation();
  const id = useId();
  const [hooks, setHooks] = useState<Webhook[]>([]);
  const [loading, setLoading] = useState(true);
  const [ready, setReady] = useState(false);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [name, setName] = useState('');
  const [url, setUrl] = useState('');
  const [events, setEvents] = useState<PadEvent[]>(['pad.created', 'pad.updated']);
  const [secret, setSecret] = useState('');
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [deliveries, setDeliveries] = useState<Record<string, Delivery[]>>({});
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const secretRef = useRef<HTMLInputElement>(null);
  const nameRef = useRef<HTMLInputElement>(null);
  // Row to focus once a deleted webhook has left the list (#33): the
  // row that takes its place, or the previous one when the last row
  // goes, so focus is never dropped on body while rows remain.
  const pendingFocusRef = useRef<number | null>(null);
  const listRef = useRef<HTMLUListElement>(null);

  useEffect(() => {
    const pending = pendingFocusRef.current;
    if (pending === null) return;
    pendingFocusRef.current = null;
    const rows = listRef.current?.querySelectorAll<HTMLElement>('.webhooks__item');
    if (rows && rows.length > 0) rows[Math.min(pending, rows.length - 1)]?.focus();
  }, [hooks]);

  // Showing/cancelling the inline delete confirmation unmounts the
  // focused button: hand focus back to the row instead of body.
  useEffect(() => {
    if (!confirmDelete) return;
    const at = hooks.findIndex(row => row.id === confirmDelete);
    const rows = listRef.current?.querySelectorAll<HTMLElement>('.webhooks__item');
    if (at >= 0) rows?.[at]?.focus();
    // Only when the confirmation opens, not on every hooks change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [confirmDelete]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setReady(false);
    setError('');
    withFallback(
      api.get<{ webhooks?: Webhook[] }>('/api/webhooks', { signal: controller.signal }),
      t('webhooks.loadFailed'),
    ).then(result => {
      if (controller.signal.aborted) return;
      setHooks(Array.isArray(result.webhooks) ? result.webhooks : []);
      setReady(true);
    }).catch(cause => {
      if (!controller.signal.aborted) setError(cause.message);
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
    // t is stable enough here; reloads are driven by loadAttempt.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadAttempt]);

  const toggleEvent = (event: PadEvent, checked: boolean) => {
    setEvents(previous => checked
      ? [...previous, event]
      : previous.filter(item => item !== event));
  };

  const create = async (formEvent: React.FormEvent) => {
    formEvent.preventDefault();
    if (busy || !name.trim() || !url.trim() || events.length === 0) return;
    setBusy(true); setError(''); setMessage('');
    try {
      const result = await withFallback(
        api.post<{ webhook: Webhook; secret: string }>('/api/webhooks', {
          body: { name: name.trim(), url: url.trim(), events },
        }),
        t('webhooks.createFailed'),
      );
      setSecret(result.secret);
      setVisible(false);
      setHooks(previous => [result.webhook, ...previous]);
      setName(''); setUrl('');
      setMessage(t('webhooks.created'));
      window.setTimeout(() => secretRef.current?.focus(), 0);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t('webhooks.createFailed'));
    } finally { setBusy(false); }
  };

  const acknowledgeSecret = () => {
    setSecret('');
    setVisible(false);
    setMessage(t('webhooks.secretAcknowledged'));
    window.setTimeout(() => nameRef.current?.focus(), 0);
  };

  const copySecret = async () => {
    try {
      await navigator.clipboard.writeText(secret);
      setMessage(t('webhooks.secretCopied'));
      setError('');
    } catch {
      setError(t('webhooks.copyFailed'));
    }
  };

  const patch = async (hook: Webhook, body: Partial<Webhook>) => {
    setBusy(true); setError(''); setMessage('');
    try {
      const result = await withFallback(
        api.patch<{ webhook: Webhook }>(`/api/webhooks/${encodeURIComponent(hook.id)}`, { body }),
        t('webhooks.updateFailed'),
      );
      setHooks(previous => previous.map(row => row.id === hook.id ? result.webhook : row));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t('webhooks.updateFailed'));
    } finally { setBusy(false); }
  };

  const remove = async (hook: Webhook) => {
    setBusy(true); setError(''); setMessage('');
    try {
      await withFallback(
        api.delete(`/api/webhooks/${encodeURIComponent(hook.id)}`),
        t('webhooks.deleteFailed'),
      );
      pendingFocusRef.current = Math.max(0, hooks.findIndex(row => row.id === hook.id));
      setHooks(previous => previous.filter(row => row.id !== hook.id));
      setConfirmDelete(null);
      setMessage(t('webhooks.deletedMessage', { name: hook.name }));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t('webhooks.deleteFailed'));
    } finally { setBusy(false); }
  };

  const sendTest = async (hook: Webhook) => {
    setBusy(true); setError(''); setMessage('');
    try {
      const result = await withFallback(
        api.post<{ delivery: Delivery }>(`/api/webhooks/${encodeURIComponent(hook.id)}/test`),
        t('webhooks.testFailed'),
      );
      setDeliveries(previous => ({
        ...previous,
        [hook.id]: [result.delivery, ...(previous[hook.id] ?? [])],
      }));
      setMessage(result.delivery.status === 'success'
        ? t('webhooks.testSucceeded', { name: hook.name })
        : t('webhooks.testFailedStatus', {
          name: hook.name,
          status: result.delivery.response_status ?? result.delivery.error ?? result.delivery.status,
        }));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t('webhooks.testFailed'));
    } finally { setBusy(false); }
  };

  const toggleDeliveries = async (hook: Webhook) => {
    if (deliveries[hook.id]) {
      setDeliveries(previous => {
        const next = { ...previous };
        delete next[hook.id];
        return next;
      });
      return;
    }
    setBusy(true); setError('');
    try {
      const result = await withFallback(
        api.get<{ deliveries?: Delivery[] }>(
          `/api/webhooks/${encodeURIComponent(hook.id)}/deliveries`,
        ),
        t('webhooks.deliveriesFailed'),
      );
      setDeliveries(previous => ({
        ...previous,
        [hook.id]: Array.isArray(result.deliveries) ? result.deliveries : [],
      }));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t('webhooks.deliveriesFailed'));
    } finally { setBusy(false); }
  };

  /* ── keyboard navigation between rows (#33) ──
     Every row was Tab-only (several controls per row) and arrows
     were inert. Up/Down walk the rows, Home/End go to the ends,
     no wrap-around. Focus only: Enter/Space keep activating the
     focused control, Tab from a focused row reaches its actions.
     Arrows inside form fields and selects stay theirs. */
  const onListKeyDown = (event: React.KeyboardEvent<HTMLUListElement>) => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const target = event.target as HTMLElement;
    if (target.closest('.ap-select, input, textarea, select, [contenteditable="true"]')) return;
    const current = target.closest<HTMLElement>('.webhooks__item');
    if (!current) return;
    const rows = Array.from(
      event.currentTarget.querySelectorAll<HTMLElement>('.webhooks__item'),
    );
    const at = rows.indexOf(current);
    if (at < 0) return;
    const next = event.key === 'Home'
      ? rows[0]
      : event.key === 'End'
        ? rows.at(-1)
        : rows[at + (event.key === 'ArrowDown' ? 1 : -1)];
    event.preventDefault();
    next?.focus();
  };

  return <section className="webhooks" aria-labelledby={`${id}-title`}>
    <h3 id={`${id}-title`}>{t('webhooks.title')}</h3>
    <p>{t('webhooks.intro')}</p>
    {loading ? <p role="status">{t('webhooks.loading')}</p> : !ready
      ? <button type="button" onClick={() => setLoadAttempt(attempt => attempt + 1)}>{t('webhooks.reload')}</button>
      : <>
        <form onSubmit={create}>
          <fieldset disabled={busy || Boolean(secret)}>
            <legend>{t('webhooks.newWebhook')}</legend>
            <label htmlFor={`${id}-name`}>{t('webhooks.nameLabel')}</label>
            <input ref={nameRef} id={`${id}-name`} value={name} onChange={e => setName(e.target.value)} maxLength={120} required placeholder={t('webhooks.namePlaceholder')} />
            <label htmlFor={`${id}-url`}>{t('webhooks.urlLabel')}</label>
            <input id={`${id}-url`} type="url" value={url} onChange={e => setUrl(e.target.value)} maxLength={2048} required placeholder="https://…" />
            <p>{t('webhooks.urlHint')}</p>
            <fieldset>
              <legend>{t('webhooks.eventsLabel')}</legend>
              {PAD_EVENTS.map(event => (
                <label key={event} className="webhooks__checkbox">
                  <input
                    type="checkbox"
                    checked={events.includes(event)}
                    onChange={e => toggleEvent(event, e.target.checked)}
                  />
                  {t(`webhooks.event.${event}`)}
                </label>
              ))}
            </fieldset>
            <button type="submit" disabled={!name.trim() || !url.trim() || events.length === 0 || busy || Boolean(secret)}>
              {busy ? t('webhooks.busy') : t('webhooks.create')}
            </button>
          </fieldset>
        </form>
        {secret && <div className="webhooks__secret">
          <label htmlFor={`${id}-secret`}>{t('webhooks.secretLabel')}</label>
          <input ref={secretRef} id={`${id}-secret`} type={visible ? 'text' : 'password'} value={secret} readOnly autoComplete="off" spellCheck={false} />
          <div className="webhooks__row">
            <button type="button" aria-pressed={visible} onClick={() => setVisible(value => !value)}>
              {visible ? t('webhooks.hideSecret') : t('webhooks.showSecret')}
            </button>
            <button type="button" onClick={() => void copySecret()}>{t('webhooks.copySecret')}</button>
            <button type="button" onClick={acknowledgeSecret}>{t('webhooks.savedSecret')}</button>
          </div>
          <p>{t('webhooks.secretWarning')}</p>
        </div>}
        <h4>{t('webhooks.yourWebhooks')}</h4>
        {hooks.length === 0 && <p>{t('webhooks.none')}</p>}
        <ul ref={listRef} className="webhooks__list" onKeyDown={onListKeyDown}>{hooks.map(hook => <li key={hook.id} className="webhooks__item" tabIndex={-1}>
          <strong>{hook.name}</strong>
          <span> {hook.active ? t('webhooks.active') : t('webhooks.inactive')}</span>
          <div className="webhooks__url">{hook.url}</div>
          <div>{hook.events.map(event => t(`webhooks.event.${event}`)).join(' · ')}</div>
          {hook.consecutive_failures > 0 && (
            <div>{t('webhooks.consecutiveFailures', { count: hook.consecutive_failures })}</div>
          )}
          <div className="webhooks__row">
            <button type="button" disabled={busy} onClick={() => void patch(hook, { active: !hook.active })}>
              {hook.active ? t('webhooks.deactivate', { name: hook.name }) : t('webhooks.activate', { name: hook.name })}
            </button>
            <button type="button" disabled={busy} onClick={() => void sendTest(hook)}>
              {t('webhooks.sendTest', { name: hook.name })}
            </button>
            <button type="button" disabled={busy} aria-expanded={Boolean(deliveries[hook.id])} onClick={() => void toggleDeliveries(hook)}>
              {t('webhooks.deliveries', { name: hook.name })}
            </button>
            {confirmDelete === hook.id
              ? <>
                <span>{t('webhooks.deleteWarning')}</span>
                <button type="button" disabled={busy} onClick={() => void remove(hook)}>
                  {t('webhooks.confirmDelete', { name: hook.name })}
                </button>
                <button type="button" disabled={busy} onClick={() => {
                  setConfirmDelete(null);
                  // The cancel button unmounts: focus back to the row.
                  const at = hooks.findIndex(row => row.id === hook.id);
                  requestAnimationFrame(() => {
                    listRef.current?.querySelectorAll<HTMLElement>('.webhooks__item')[at]?.focus();
                  });
                }}>
                  {t('sidebar.bulkCancel')}
                </button>
              </>
              : <button type="button" disabled={busy} onClick={() => setConfirmDelete(hook.id)}>
                {t('webhooks.delete', { name: hook.name })}
              </button>}
          </div>
          {deliveries[hook.id] && (
            (deliveries[hook.id] ?? []).length === 0
              ? <p>{t('webhooks.noDeliveries')}</p>
              : <ul className="webhooks__deliveries">{(deliveries[hook.id] ?? []).map(delivery => (
                <li key={delivery.id}>
                  {new Date(delivery.created_at).toLocaleString(i18n.language)}
                  {' — '}{delivery.event}
                  {' — '}{t(`webhooks.deliveryStatus.${delivery.status}`)}
                  {delivery.response_status != null && ` (HTTP ${delivery.response_status})`}
                  {' — '}{t('webhooks.attempts', { count: delivery.attempts })}
                  {delivery.error && ` — ${delivery.error}`}
                </li>
              ))}</ul>
          )}
        </li>)}</ul>
      </>}
    {error && <p role="alert">{error}</p>}
    {message && <p role="status" aria-live="polite">{message}</p>}
  </section>;
}
