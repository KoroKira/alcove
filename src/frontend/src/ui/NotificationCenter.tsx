import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AtSign, Bell, Bot, CheckCheck, Gauge, MessageSquare, Settings2, Share2, UserPlus, X } from 'lucide-react';
import { apiRequest } from '../api/client';
import { sharedGet } from '../lib/sharedRequest';
import './NotificationCenter.scss';

/**
 * Notifications center (issue #74): bell + panel, read/unread state,
 * per-type preferences. Realtime over /ws/notifications with a bounded
 * 60s polling fallback; every push is only a hint to refetch, the REST
 * list stays the source of truth. Agent/API writes carry a distinct
 * "agent" label so they never look like a human collaborator.
 */

export type NotificationType =
  | 'pad_shared'
  | 'pad_share_removed'
  | 'agent_write'
  | 'invitation_request'
  | 'invitation_accepted'
  | 'key_budget'
  | 'agent_approval'
  | 'mention'
  | 'comment';

export interface AlcoveNotification {
  id: string;
  type: NotificationType;
  actor_user_id: string | null;
  actor_type: 'user' | 'agent' | 'system';
  pad_id: string | null;
  payload: {
    pad_name?: string;
    role?: string;
    actor_name?: string;
    email?: string;
    action?: string;
    count?: number;
    comment_id?: string;
    key_name?: string;
    key_kind?: string;
    budget?: string;
    limit?: number;
    used?: number;
    threshold?: number;
    thread_id?: string;
    excerpt?: string;
  };
  read_at: string | null;
  created_at: string | null;
}

const PREF_TYPES: NotificationType[] = [
  'pad_shared',
  'pad_share_removed',
  'agent_write',
  'invitation_request',
  'invitation_accepted',
  'key_budget',
  'agent_approval',
  'mention',
  'comment',
];

const POLL_MS = 60_000;

interface NotificationCenterProps {
  onOpenPad?: ((padId: string) => void) | undefined;
  variant?: 'header' | 'rail';
}

const NotificationCenter: React.FC<NotificationCenterProps> = ({ onOpenPad, variant = 'header' }) => {
  const { t, i18n } = useTranslation();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<AlcoveNotification[]>([]);
  const [unread, setUnread] = useState(0);
  const [error, setError] = useState(false);
  const [showPrefs, setShowPrefs] = useState(false);
  const [prefs, setPrefs] = useState<Record<string, boolean>>({});
  const rootRef = useRef<HTMLDivElement>(null);

  const refresh = useCallback(async () => {
    try {
      const data = await sharedGet<{ notifications: AlcoveNotification[]; unread_count: number }>(
        '/api/notifications?limit=50',
      );
      setItems(data.notifications);
      setUnread(data.unread_count);
      setError(false);
    } catch {
      setError(true);
    }
  }, []);

  useEffect(() => {
    void refresh();
    // Polling is only a fallback for the WebSocket hint below: a hidden
    // tab gains nothing from it (60 requests/hour for a badge nobody
    // sees), so skip ticks while hidden and catch up once on return.
    const timer = window.setInterval(() => {
      if (!document.hidden) void refresh();
    }, POLL_MS);
    const onVisible = () => { if (!document.hidden) void refresh(); };
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [refresh]);

  useEffect(() => {
    let socket: WebSocket | null = null;
    let closed = false;
    try {
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      socket = new WebSocket(`${proto}//${window.location.host}/ws/notifications`);
      socket.onmessage = () => { void refresh(); };
      socket.onerror = () => { socket?.close(); };
    } catch {
      socket = null;
    }
    return () => {
      closed = true;
      void closed;
      socket?.close();
    };
  }, [refresh]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (event: KeyboardEvent) => {
      // Capture + stopPropagation : Echap ferme le panneau seul, pas
      // la vue derriere (dashboard) ; focus rendu a la cloche.
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        setOpen(false);
        rootRef.current?.querySelector<HTMLElement>('button')?.focus();
      }
    };
    const onClick = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('mousedown', onClick);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      document.removeEventListener('mousedown', onClick);
    };
  }, [open]);

  const toggleOpen = () => {
    setOpen(prev => {
      if (!prev) void refresh();
      return !prev;
    });
  };

  const markRead = async (item: AlcoveNotification) => {
    if (!item.read_at) {
      setItems(prev => prev.map(n => (n.id === item.id ? { ...n, read_at: new Date().toISOString() } : n)));
      setUnread(prev => Math.max(0, prev - 1));
      try {
        await apiRequest(`/api/notifications/${item.id}/read`, { method: 'POST' });
      } catch {
        void refresh();
      }
    }
    if (item.pad_id && onOpenPad) {
      onOpenPad(item.pad_id);
      setOpen(false);
    }
  };

  const markAllRead = async () => {
    setItems(prev => prev.map(n => ({ ...n, read_at: n.read_at ?? new Date().toISOString() })));
    setUnread(0);
    try {
      await apiRequest('/api/notifications/read-all', { method: 'POST' });
    } catch {
      void refresh();
    }
  };

  const loadPrefs = async () => {
    setShowPrefs(prev => !prev);
    try {
      const data = await apiRequest<{ preferences: Record<string, boolean> }>(
        '/api/notifications/preferences',
      );
      setPrefs(data.preferences);
    } catch {
      setError(true);
    }
  };

  const togglePref = async (type: NotificationType, enabled: boolean) => {
    setPrefs(prev => ({ ...prev, [type]: enabled }));
    try {
      const data = await apiRequest<{ preferences: Record<string, boolean> }>(
        '/api/notifications/preferences',
        { method: 'PUT', body: { preferences: { [type]: enabled } } },
      );
      setPrefs(data.preferences);
    } catch {
      void loadPrefs();
    }
  };

  const describe = (item: AlcoveNotification): string => {
    const p = item.payload ?? {};
    switch (item.type) {
      case 'pad_shared':
        return t('notifications.padShared', {
          actor: p.actor_name || t('notifications.someone'),
          pad: p.pad_name || '',
          role: t(`notifications.role.${p.role === 'viewer' ? 'viewer' : 'editor'}`),
        });
      case 'pad_share_removed':
        return t('notifications.padShareRemoved', {
          actor: p.actor_name || t('notifications.someone'),
          pad: p.pad_name || '',
        });
      case 'agent_write':
        return t(p.action === 'created' ? 'notifications.agentCreated' : 'notifications.agentUpdated', {
          pad: p.pad_name || '',
          count: p.count ?? 1,
        });
      case 'invitation_request':
        return t('notifications.invitationRequest', { email: p.email || '' });
      case 'invitation_accepted':
        return t('notifications.invitationAccepted', { email: p.email || '' });
      case 'key_budget':
        return t('notifications.keyBudget', {
          name: p.key_name || '',
          used: p.used ?? 0,
          limit: p.limit ?? 0,
          budget: t(`notifications.keyBudgetDimension.${p.budget ?? 'calls'}`),
        });
      case 'agent_approval':
        return t('notifications.agentApproval', {
          name: p.key_name || '',
          pad: p.pad_name || '',
        });
      case 'mention':
        return t('notifications.mention', {
          actor: p.actor_name || t('notifications.someone'),
          pad: p.pad_name || '',
        });
      case 'comment':
        return t(
          p.action === 'resolved'
            ? 'notifications.commentResolved'
            : p.action === 'reopened'
              ? 'notifications.commentReopened'
              : 'notifications.commentReply',
          {
            actor: p.actor_name || t('notifications.someone'),
            pad: p.pad_name || '',
          },
        );
      default:
        return t('notifications.title');
    }
  };

  const iconFor = (item: AlcoveNotification) => {
    if (item.actor_type === 'agent' || item.type === 'agent_write') return <Bot size={15} />;
    if (item.type.startsWith('invitation')) return <UserPlus size={15} />;
    if (item.type === 'mention') return <AtSign size={15} />;
    if (item.type === 'comment') return <MessageSquare size={15} />;
    if (item.type === 'key_budget') return <Gauge size={15} />;
    if (item.type === 'agent_approval') return <Bot size={15} />;
    return <Share2 size={15} />;
  };

  const formatDate = (iso: string | null) => {
    if (!iso) return '';
    const date = new Date(iso);
    return Number.isNaN(date.getTime())
      ? ''
      : date.toLocaleString(i18n.language, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  };

  /* ── keyboard list navigation (#33) ──
     Every notification is a real button (Enter/Space opens it), but
     arrows were inert and reaching the last of up to 50 items meant
     Tabbing through all of them. Up/Down walk the list, Home/End go
     to the ends, no wrap-around. Focus only; opening stays on
     Enter/Space, and the header, preferences and mark-all controls
     stay reachable with Tab as before. */
  const onListKeyDown = (e: React.KeyboardEvent<HTMLUListElement>) => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return;
    const item = (e.target as HTMLElement).closest<HTMLButtonElement>('.notif-center__item');
    if (!item) return;
    const items = Array.from(
      e.currentTarget.querySelectorAll<HTMLButtonElement>('.notif-center__item:not(:disabled)'),
    );
    const at = items.indexOf(item);
    if (at < 0) return;
    const next = e.key === 'Home'
      ? items[0]
      : e.key === 'End'
        ? items.at(-1)
        : items[at + (e.key === 'ArrowDown' ? 1 : -1)];
    e.preventDefault();
    next?.focus();
  };

  return (
    <div className={`notif-center notif-center--${variant}`} ref={rootRef}>
      <button
        type="button"
        className="notif-center__bell"
        onClick={toggleOpen}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={unread > 0
          ? t('notifications.bellUnread', { count: unread })
          : t('notifications.title')}
        title={t('notifications.title')}
      >
        <Bell size={variant === 'rail' ? 19 : 16} />
        {unread > 0 && (
          <span className="notif-center__badge" aria-hidden="true">
            {unread > 99 ? '99+' : unread}
          </span>
        )}
      </button>

      {open && (
        <section className="notif-center__panel" role="dialog" aria-label={t('notifications.title')}>
          <header className="notif-center__header">
            <h2>{t('notifications.title')}</h2>
            <div className="notif-center__header-actions">
              <button
                type="button"
                className="notif-center__icon-btn"
                onClick={() => { void loadPrefs(); }}
                aria-expanded={showPrefs}
                aria-label={t('notifications.preferences')}
                title={t('notifications.preferences')}
              >
                <Settings2 size={15} />
              </button>
              <button
                type="button"
                className="notif-center__icon-btn"
                onClick={() => setOpen(false)}
                aria-label={t('notifications.close')}
                title={t('notifications.close')}
              >
                <X size={15} />
              </button>
            </div>
          </header>

          {showPrefs && (
            <fieldset className="notif-center__prefs">
              <legend>{t('notifications.preferences')}</legend>
              {PREF_TYPES.map(type => (
                <label key={type} className="notif-center__pref">
                  <input
                    type="checkbox"
                    checked={prefs[type] ?? true}
                    onChange={event => { void togglePref(type, event.target.checked); }}
                  />
                  <span>{t(`notifications.type.${type}`)}</span>
                </label>
              ))}
            </fieldset>
          )}

          {error && items.length === 0 ? (
            <p className="notif-center__empty" role="alert">
              {t('notifications.loadError')}{' '}
              <button type="button" className="notif-center__link" onClick={() => { void refresh(); }}>
                {t('notifications.retry')}
              </button>
            </p>
          ) : items.length === 0 ? (
            <p className="notif-center__empty">{t('notifications.empty')}</p>
          ) : (
            <>
              <ul className="notif-center__list" onKeyDown={onListKeyDown}>
                {items.map(item => (
                  <li key={item.id}>
                    <button
                      type="button"
                      className={`notif-center__item${item.read_at ? '' : ' notif-center__item--unread'}`}
                      onClick={() => { void markRead(item); }}
                    >
                      <span className="notif-center__item-icon" aria-hidden="true">{iconFor(item)}</span>
                      <span className="notif-center__item-body">
                        <span className="notif-center__item-text">{describe(item)}</span>
                        <span className="notif-center__item-meta">
                          {item.actor_type === 'agent' && (
                            <span className="notif-center__agent-tag">{t('notifications.agent')}</span>
                          )}
                          <time dateTime={item.created_at ?? undefined}>{formatDate(item.created_at)}</time>
                          {!item.read_at && (
                            <span className="notif-center__unread-dot" aria-label={t('notifications.unread')} />
                          )}
                        </span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
              {unread > 0 && (
                <footer className="notif-center__footer">
                  <button type="button" className="notif-center__mark-all" onClick={() => { void markAllRead(); }}>
                    <CheckCheck size={14} /> {t('notifications.markAllRead')}
                  </button>
                </footer>
              )}
            </>
          )}
        </section>
      )}
    </div>
  );
};

export default NotificationCenter;
