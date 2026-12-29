import { appendUnique, pageUrl, type ListPage } from '../lib/listPage';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { RotateCcw, Trash2, X } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { api } from '../api/client';
import { useConfirm } from './primitives';
import './TrashDialog.scss';

type TrashedPad = {
  id: string;
  display_name: string;
  pad_type: string;
  deleted_at: string | null;
};

interface Props {
  onClose: () => void;
}

const TrashDialog: React.FC<Props> = ({ onClose }) => {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const confirm = useConfirm();
  const [pads, setPads] = useState<TrashedPad[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [restoringId, setRestoringId] = useState<string | null>(null);
  const [purgingId, setPurgingId] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState('');
  const dialogRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  // Row index to focus once a restored/purged row has left the list
  // (#33): the row that takes its place, or the previous one when the
  // last row goes, so focus is never dropped on body or the close
  // button while rows remain.
  const pendingFocusRef = useRef<number | null>(null);

  const load = useCallback(async (signal?: AbortSignal, after?: string | null) => {
    setLoading(true);
    setError('');
    try {
      const body = await api.get<ListPage & { pads: TrashedPad[] }>(pageUrl('/api/pad/trash', after), { signal, retries: 0 });
      if (signal?.aborted) return;
      setPads(old => appendUnique(after ? old : [], body.pads, pad => pad.id));
      setTotal(body.total ?? body.pads.length);
      setCursor(body.has_more ? body.next_cursor : null);
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === 'AbortError') return;
      setError(t('sidebar.trashLoadError'));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [t]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  useEffect(() => {
    const at = pendingFocusRef.current;
    if (at === null) return;
    pendingFocusRef.current = null;
    const rows = dialogRef.current?.querySelectorAll<HTMLElement>('.trash-dialog__item');
    const target = rows && rows.length > 0 ? rows[Math.min(at, rows.length - 1)] : null;
    // Empty trash: the guided empty state shows, focus the close
    // button rather than losing it.
    (target ?? closeRef.current)?.focus();
  }, [pads]);

  useEffect(() => {
    const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeRef.current?.focus();
    return () => { if (trigger?.isConnected) trigger.focus(); };
  }, []);

  const handleDialogKeyDown = (event: React.KeyboardEvent<HTMLElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      onClose();
    }
    if (event.key !== 'Tab') return;
    const focusable = Array.from(dialogRef.current?.querySelectorAll<HTMLElement>(
      'button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]',
    ) ?? []);
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last?.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first?.focus();
    }
  };

  const restore = async (pad: TrashedPad) => {
    setRestoringId(pad.id);
    setError('');
    setAnnouncement('');
    try {
      await api.post(`/api/pad/${pad.id}/restore`);
      pendingFocusRef.current = pads.findIndex(item => item.id === pad.id);
      setTotal(value => value === null ? null : value - 1);
      setPads(current => current.filter(item => item.id !== pad.id));
      setAnnouncement(t('sidebar.trashRestored', { name: pad.display_name }));
      await queryClient.invalidateQueries({ queryKey: ['padTabs'] });
    } catch {
      setError(t('sidebar.trashRestoreError'));
    } finally {
      setRestoringId(null);
    }
  };

  // Permanent deletion is owner-only server-side and only from the
  // trash; the confirmation names the pad so a misclick on the wrong
  // row is visible before anything irreversible happens.
  const purge = async (pad: TrashedPad) => {
    const confirmed = await confirm({
      title: t('sidebar.trashPurgeConfirmTitle', { name: pad.display_name }),
      message: t('sidebar.trashPurgeConfirmMessage'),
      confirmLabel: t('sidebar.trashPurge'),
      danger: true,
    });
    if (!confirmed) return;
    setPurgingId(pad.id);
    setError('');
    setAnnouncement('');
    try {
      await api.delete(`/api/pad/${pad.id}/permanent`);
      pendingFocusRef.current = pads.findIndex(item => item.id === pad.id);
      setTotal(value => value === null ? null : value - 1);
      setPads(current => current.filter(item => item.id !== pad.id));
      setAnnouncement(t('sidebar.trashPurged', { name: pad.display_name }));
      await queryClient.invalidateQueries({ queryKey: ['padTabs'] });
    } catch {
      setError(t('sidebar.trashPurgeError'));
    } finally {
      setPurgingId(null);
    }
  };

  /* ── keyboard navigation between rows (#33) ──
     Every row was two Tab stops (Restore / Delete forever) and
     arrows were inert. Up/Down walk the rows, Home/End go to the
     ends, no wrap-around. Focus only: Enter and Space keep
     activating the focused button, Tab from a focused row reaches
     its two actions, Escape and the Tab trap above are unchanged. */
  const onListKeyDown = (event: React.KeyboardEvent<HTMLUListElement>) => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const target = event.target as HTMLElement;
    const current = target.closest<HTMLElement>('.trash-dialog__item');
    if (!current) return;
    const rows = Array.from(
      event.currentTarget.querySelectorAll<HTMLElement>('.trash-dialog__item'),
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

  const date = (value: string | null) => {
    if (!value) return '';
    const parsed = new Date(value);
    if (Number.isNaN(parsed.getTime())) return '';
    return new Intl.DateTimeFormat(i18n.language, { dateStyle: 'medium' }).format(parsed);
  };

  return (
    <div className="trash-dialog__backdrop" onMouseDown={event => {
      if (event.target === event.currentTarget) onClose();
    }}>
      <section ref={dialogRef} onKeyDown={handleDialogKeyDown} className="trash-dialog" role="dialog" aria-modal="true" aria-labelledby="trash-dialog-title" aria-busy={loading || restoringId !== null || purgingId !== null}>
        <header className="trash-dialog__header">
          <div className="trash-dialog__heading">
            <Trash2 size={18} aria-hidden="true" />
            <h2 id="trash-dialog-title">{t('sidebar.trashTitle')}{total !== null && ` (${total})`}</h2>
          </div>
          <button ref={closeRef} className="trash-dialog__close" type="button" onClick={onClose} aria-label={t('common.close')}>
            <X size={17} />
          </button>
        </header>

        <div className="trash-dialog__body">
          <p className="trash-dialog__announcement" role="status">{announcement}</p>
          {loading ? <p className="trash-dialog__status">{t('sidebar.trashLoading')}</p> : null}
          {!loading && error ? (
            <div className="trash-dialog__error" role="alert">
              <span>{error}</span>
              <button type="button" onClick={() => void load(undefined, cursor)}>{t('sidebar.trashRetry')}</button>
            </div>
          ) : null}
          {!loading && !error && total === 0 ? (
            <p className="trash-dialog__status">{t('sidebar.trashEmpty')}</p>
          ) : null}
          {pads.length > 0 ? (
            <ul className="trash-dialog__list" onKeyDown={onListKeyDown}>
              {pads.map(pad => (
                // tabIndex -1: reachable with the arrow keys above, no
                // extra Tab stop. Tab from a focused row reaches its
                // Restore / Delete forever buttons.
                <li className="trash-dialog__item" key={pad.id} tabIndex={-1}>
                  <div className="trash-dialog__item-copy">
                    <strong>{pad.display_name}</strong>
                    <span>{date(pad.deleted_at) ? t('sidebar.trashDeletedAt', { date: date(pad.deleted_at) }) : t('sidebar.trashOnlyRestore')}</span>
                  </div>
                  <div className="trash-dialog__item-actions">
                    <button
                      className="trash-dialog__restore"
                      type="button"
                      onClick={() => void restore(pad)}
                      disabled={loading || restoringId !== null || purgingId !== null}
                      aria-label={`${t('sidebar.trashRestore')} ${pad.display_name}`}
                      title={t('sidebar.trashRestore')}
                    >
                      <RotateCcw size={14} />
                      <span>{t('sidebar.trashRestore')}</span>
                    </button>
                    <button
                      className="trash-dialog__purge"
                      type="button"
                      onClick={() => void purge(pad)}
                      disabled={loading || restoringId !== null || purgingId !== null}
                      aria-label={`${t('sidebar.trashPurge')} ${pad.display_name}`}
                      title={t('sidebar.trashPurge')}
                    >
                      <Trash2 size={14} />
                      <span>{t('sidebar.trashPurge')}</span>
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          ) : null}
          {cursor && total !== null && !error && (
            <button type="button" disabled={loading || !!restoringId || !!purgingId}
              onClick={() => void load(undefined, cursor)}>
              {t('dashboard.showMore', { count: total - pads.length })}
            </button>
          )}
        </div>
        <footer className="trash-dialog__footer">{t('sidebar.trashRetention')}</footer>
      </section>
    </div>
  );
};

export default TrashDialog;
