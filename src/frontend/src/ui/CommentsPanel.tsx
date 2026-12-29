import Highlights from './Highlights';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, MessageSquare, RotateCcw, X } from 'lucide-react';
import { apiRequest } from '../api/client';
import { plainQuote, type TextAnchor } from '../lib/commentAnchors';
import { Button, EmptyState, IconButton, useConfirm, useToast } from './primitives';
import './CommentsPanel.scss';

/**
 * Pad comments (issue #73): one-level threads anchored to the pad or
 * to a text selection inside it, @mentions among people with pad
 * access, author edit/delete and resolve/reopen. Matte panel, violet
 * kept for mentions, the resolved marker and anchor quotes. The REST
 * list is the source of truth; every mutation refetches it.
 */

export interface PadComment {
  id: string;
  pad_id: string;
  parent_id: string | null;
  author: { id: string | null; username: string; name: string; guest?: boolean };
  body: string;
  deleted: boolean;
  anchor_id: string | null;
  anchor_label: string | null;
  anchor_quote: string | null;
  anchor_prefix: string | null;
  anchor_suffix: string | null;
  anchor_start: number | null;
  anchor_end: number | null;
  mentioned_user_ids: string[];
  resolved_at: string | null;
  resolved_by: string | null;
  edited_at: string | null;
  created_at: string | null;
  mine: boolean;
  replies: PadComment[];
}

export interface CommentParticipant {
  id: string;
  username: string;
  name: string;
  role: string;
}

interface CommentsPayload {
  threads: PadComment[];
  participants: CommentParticipant[];
  can_comment: boolean;
  role: string | null;
  current_user_id: string;
  open_count: number;
}

interface ComposerProps {
  participants: CommentParticipant[];
  placeholder: string;
  submitLabel: string;
  initialBody?: string;
  autoFocus?: boolean;
  onCancel?: (() => void) | undefined;
  onSubmit: (body: string, mentionUserIds: string[]) => Promise<void>;
}

const MENTION_AT_CARET = /@([A-Za-z0-9][A-Za-z0-9._-]{0,63})?$/;

function Composer({
  participants, placeholder, submitLabel, initialBody = '', autoFocus, onCancel, onSubmit,
}: ComposerProps) {
  const { t } = useTranslation();
  const [body, setBody] = useState(initialBody);
  const [mentionIds, setMentionIds] = useState<string[]>([]);
  const [query, setQuery] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const areaRef = useRef<HTMLTextAreaElement>(null);

  const suggestions = useMemo(() => {
    if (query === null) return [];
    const q = query.toLowerCase();
    return participants
      .filter(p => p.username.toLowerCase().includes(q) || p.name.toLowerCase().includes(q))
      .slice(0, 6);
  }, [participants, query]);

  const handleChange = (value: string) => {
    setBody(value);
    const caret = areaRef.current?.selectionStart ?? value.length;
    const match = MENTION_AT_CARET.exec(value.slice(0, caret));
    setQuery(match ? (match[1] ?? '') : null);
  };

  const pick = (person: CommentParticipant) => {
    const area = areaRef.current;
    const caret = area?.selectionStart ?? body.length;
    const before = body.slice(0, caret).replace(MENTION_AT_CARET, `@${person.username} `);
    const next = before + body.slice(caret);
    setBody(next);
    setMentionIds(prev => (prev.includes(person.id) ? prev : [...prev, person.id]));
    setQuery(null);
    requestAnimationFrame(() => {
      area?.focus();
      area?.setSelectionRange(before.length, before.length);
    });
  };

  const submit = async () => {
    if (!body.trim() || busy) return;
    setBusy(true);
    try {
      // Only keep ids whose @token is still in the text.
      const kept = mentionIds.filter(id => {
        const person = participants.find(p => p.id === id);
        return person !== undefined && body.includes(`@${person.username}`);
      });
      await onSubmit(body.trim(), kept);
      setBody('');
      setMentionIds([]);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="comments-composer">
      <textarea
        ref={areaRef}
        value={body}
        rows={3}
        maxLength={4000}
        placeholder={placeholder}
        aria-label={placeholder}
        autoFocus={autoFocus}
        onChange={event => handleChange(event.target.value)}
        onKeyDown={event => {
          if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
            event.preventDefault();
            void submit();
          }
          if (event.key === 'Escape' && query !== null) setQuery(null);
        }}
      />
      {query !== null && suggestions.length > 0 && (
        <ul className="comments-composer__mentions" aria-label={t('comments.mentionHint')}>
          {suggestions.map(person => (
            <li key={person.id}>
              <button type="button" onClick={() => pick(person)}>
                <span className="comments-composer__mention-name">{person.name}</span>
                <span className="comments-composer__mention-handle">@{person.username}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="comments-composer__actions">
        {onCancel && (
          <Button variant="ghost" size="sm" onClick={onCancel}>{t('comments.cancel')}</Button>
        )}
        <Button size="sm" loading={busy} disabled={!body.trim()} onClick={() => { void submit(); }}>
          {submitLabel}
        </Button>
      </div>
    </div>
  );
}

function renderBody(body: string, usernames: Set<string>) {
  const parts = body.split(/(@[A-Za-z0-9][A-Za-z0-9._-]{0,63})/g);
  return parts.map((part, index) => {
    if (part.startsWith('@') && usernames.has(part.slice(1).toLowerCase().replace(/\.$/, ''))) {
      return <span key={index} className="comments-panel__mention">{part}</span>;
    }
    return <React.Fragment key={index}>{part}</React.Fragment>;
  });
}

interface CommentsPanelProps {
  highlightDraft?: boolean;
  padId: string;
  padTitle?: string | undefined;
  onClose: () => void;
  /** Selection anchor waiting for its first comment (document pads). */
  pendingAnchor?: TextAnchor | null | undefined;
  onClearPendingAnchor?: (() => void) | undefined;
  /** Thread to scroll to and flash (highlight click in the pad). */
  focusThreadId?: string | null | undefined;
  focusThreadNonce?: number | undefined;
  /** Anchored threads whose passage no longer exists in the pad. */
  orphanThreadIds?: string[] | undefined;
  /** Ask the pad to reveal an anchored passage. */
  onLocateThread?: ((threadId: string) => void) | undefined;
  /** Fired after any successful mutation (anchor highlights refresh). */
  onChanged?: (() => void) | undefined;
}

const CommentsPanel: React.FC<CommentsPanelProps> = ({
  padId, padTitle, onClose, highlightDraft, pendingAnchor, onClearPendingAnchor,
  focusThreadId, focusThreadNonce, orphanThreadIds, onLocateThread, onChanged,
}) => {
  const { t, i18n } = useTranslation();
  const [showHighlights, setShowHighlights] = useState(false);
  useEffect(() => {
    if (pendingAnchor || focusThreadId) {
      setShowHighlights(Boolean(highlightDraft || focusThreadId?.startsWith('highlight:')));
    }
  }, [pendingAnchor, highlightDraft, focusThreadId, focusThreadNonce]);
  const confirm = useConfirm();
  const { toast } = useToast();
  const [data, setData] = useState<CommentsPayload | null>(null);
  const [error, setError] = useState(false);
  const [showResolved, setShowResolved] = useState(true);
  const [replyTo, setReplyTo] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const payload = await apiRequest<CommentsPayload>(`/api/pad/${padId}/comments`);
      setData(payload);
      setError(false);
    } catch {
      setError(true);
    }
  }, [padId]);

  useEffect(() => { void refresh(); }, [refresh]);

  // Capture + stopPropagation : Échap ferme le panneau seul, pas la
  // vue derrière (dashboard, mode focus). La liste de mentions
  // ouverte dans le compositeur est la surface du dessus : Échap la
  // referme d'abord, le panneau reste ouvert.
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      const target = event.target;
      if (target instanceof Element
        && target.closest('.comments-composer')
        && document.querySelector('.comments-composer__mentions')) return;
      event.preventDefault();
      event.stopPropagation();
      onCloseRef.current();
    };
    document.addEventListener('keydown', onKey, true);
    return () => document.removeEventListener('keydown', onKey, true);
  }, []);

  const mutate = useCallback(async (request: () => Promise<unknown>) => {
    try {
      await request();
      await refresh();
      onChanged?.();
    } catch {
      toast({ message: t('comments.actionError'), tone: 'error' });
      throw new Error('comment action failed');
    }
  }, [refresh, t, toast, onChanged]);

  // Highlight click in the pad: bring the thread into view and flash it.
  const [flashThreadId, setFlashThreadId] = useState<string | null>(null);
  useEffect(() => {
    if (!focusThreadId || !data) return;
    const el = document.getElementById(`comment-thread-${focusThreadId}`);
    if (!el) return;
    el.scrollIntoView({ block: 'center', behavior: 'smooth' });
    setFlashThreadId(focusThreadId);
    const timer = setTimeout(() => setFlashThreadId(null), 1600);
    return () => clearTimeout(timer);
  }, [focusThreadId, focusThreadNonce, data]);

  // A fresh selection anchor: put the caret in the footer composer.
  const footerRef = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!pendingAnchor) return;
    footerRef.current?.querySelector('textarea')?.focus();
  }, [pendingAnchor]);

  const usernames = useMemo(
    () => new Set((data?.participants ?? []).map(p => p.username.toLowerCase())),
    [data],
  );
  const canResolve = (thread: PadComment) =>
    thread.mine || data?.role === 'owner' || data?.role === 'admin' || data?.role === 'editor';
  const visibleThreads = (data?.threads ?? []).filter(
    thread => showResolved || !thread.resolved_at,
  );

  const formatDate = (iso: string | null) => {
    if (!iso) return '';
    const date = new Date(iso);
    return Number.isNaN(date.getTime())
      ? ''
      : date.toLocaleString(i18n.language, {
          day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
        });
  };

  const renderComment = (comment: PadComment, isRoot: boolean) => (
    // tabIndex -1: reachable with the arrow keys below, no extra Tab
    // stop. Tab from a focused comment reaches its action buttons.
    <div className="comments-panel__comment" tabIndex={-1}>
      <span className="comments-panel__avatar" aria-hidden="true">
        {(comment.author.name || comment.author.username || '?').slice(0, 1).toUpperCase()}
      </span>
      <div className="comments-panel__comment-main">
        <div className="comments-panel__meta">
          <span className="comments-panel__author">{comment.author.name || comment.author.username}</span>
          {comment.author.guest && (
            <span className="comments-panel__guest-badge">{t('guest.guestBadge')}</span>
          )}
          <time dateTime={comment.created_at ?? undefined}>{formatDate(comment.created_at)}</time>
          {comment.edited_at && !comment.deleted && <span>· {t('comments.edited')}</span>}
          {isRoot && comment.resolved_at && (
            <span className="comments-panel__resolved-tag">
              <Check size={11} aria-hidden="true" /> {t('comments.resolved')}
            </span>
          )}
        </div>
        {isRoot && comment.anchor_quote ? (
          <div className="comments-panel__anchor-quote">
            {onLocateThread && !(orphanThreadIds ?? []).includes(comment.id) ? (
              <button
                type="button"
                className="comments-panel__anchor-locate"
                title={t('comments.anchorLocate')}
                onClick={() => onLocateThread(comment.id)}
              >
                « {plainQuote(comment.anchor_quote)} »
              </button>
            ) : (
              <span>« {plainQuote(comment.anchor_quote)} »</span>
            )}
            {(orphanThreadIds ?? []).includes(comment.id) && (
              <span className="comments-panel__anchor-orphan">
                {t('comments.anchorOrphan')}
              </span>
            )}
          </div>
        ) : isRoot && comment.anchor_label ? (
          <div className="comments-panel__anchor">
            {t('comments.anchor', { label: comment.anchor_label })}
          </div>
        ) : null}
        {editing === comment.id ? (
          <Composer
            participants={data?.participants ?? []}
            placeholder={t('comments.placeholder')}
            submitLabel={t('comments.save')}
            initialBody={comment.body}
            autoFocus
            onCancel={() => setEditing(null)}
            onSubmit={async (body, mentionUserIds) => {
              await mutate(() => apiRequest(`/api/pad/${padId}/comments/${comment.id}`, {
                method: 'PATCH', body: { body, mention_user_ids: mentionUserIds },
              }));
              setEditing(null);
            }}
          />
        ) : (
          <p className={`comments-panel__body${comment.deleted ? ' comments-panel__body--deleted' : ''}`}>
            {comment.deleted ? t('comments.deleted') : renderBody(comment.body, usernames)}
          </p>
        )}
        {editing !== comment.id && (
          <div className="comments-panel__actions">
            {isRoot && data?.can_comment && (
              <button type="button" onClick={() => setReplyTo(replyTo === comment.id ? null : comment.id)}>
                {t('comments.reply')}
              </button>
            )}
            {comment.mine && !comment.deleted && (
              <>
                <button type="button" onClick={() => setEditing(comment.id)}>{t('comments.edit')}</button>
                <button
                  type="button"
                  onClick={() => {
                    void (async () => {
                      const ok = await confirm({
                        title: t('comments.deleteTitle'),
                        message: t('comments.deleteBody'),
                        danger: true,
                        confirmLabel: t('comments.delete'),
                      });
                      if (ok) {
                        await mutate(() => apiRequest(
                          `/api/pad/${padId}/comments/${comment.id}`, { method: 'DELETE' },
                        )).catch(() => undefined);
                      }
                    })();
                  }}
                >
                  {t('comments.delete')}
                </button>
              </>
            )}
            {isRoot && canResolve(comment) && (
              <button
                type="button"
                onClick={() => {
                  void mutate(() => apiRequest(
                    `/api/pad/${padId}/comments/${comment.id}/resolve`,
                    { method: 'POST', body: { resolved: !comment.resolved_at } },
                  )).catch(() => undefined);
                }}
              >
                {comment.resolved_at
                  ? <><RotateCcw size={12} aria-hidden="true" /> {t('comments.reopen')}</>
                  : <><Check size={12} aria-hidden="true" /> {t('comments.resolve')}</>}
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );

  /* ── keyboard navigation between comments (#33) ──
     Every action was a Tab stop (reply/edit/delete/resolve per
     comment, 30 stops for 9 comments) and arrows were inert.
     Up/Down walk the comments in reading order, replies included,
     Home/End go to the ends, no wrap-around. Focus only: Enter and
     Space keep activating the focused button, and arrows inside a
     composer (new comment, reply, edit, mentions) stay text editing. */
  const onThreadsKeyDown = (e: React.KeyboardEvent<HTMLOListElement>) => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const target = e.target as HTMLElement;
    if (target.closest('textarea, input, select, [contenteditable="true"], .comments-composer')) return;
    const current = target.closest<HTMLElement>('.comments-panel__comment');
    if (!current) return;
    const comments = Array.from(
      e.currentTarget.querySelectorAll<HTMLElement>('.comments-panel__comment'),
    );
    const at = comments.indexOf(current);
    if (at < 0) return;
    const next = e.key === 'Home'
      ? comments[0]
      : e.key === 'End'
        ? comments.at(-1)
        : comments[at + (e.key === 'ArrowDown' ? 1 : -1)];
    e.preventDefault();
    next?.focus();
  };

  return (
    <section className="comments-panel" role="dialog" aria-label={t('comments.title')}>
      <header className="comments-panel__header">
        <h2>
          {t(showHighlights ? 'highlights.title' : 'comments.title')}
          {!showHighlights && data && data.open_count > 0 && (
            <span className="comments-panel__count">
              {t('comments.openCount', { count: data.open_count })}
            </span>
          )}
        </h2>
        {padTitle && <span className="comments-panel__pad">{padTitle}</span>}
        <IconButton label={t('comments.close')} size="sm" onClick={onClose}>
          <X size={15} aria-hidden="true" />
        </IconButton>
      </header>

      <button className="comments-panel__switch" onClick={() => setShowHighlights(!showHighlights)}>
        {t(showHighlights ? 'comments.title' : 'highlights.title')}
      </button>
      {showHighlights ? <Highlights padId={padId}
        draft={highlightDraft && data?.can_comment ? pendingAnchor ?? null : null}
        focusId={focusThreadId?.startsWith('highlight:') ? focusThreadId.slice(10) : undefined}
        orphans={orphanThreadIds ?? []}
        changed={created => { if (created && highlightDraft) onClearPendingAnchor?.(); onChanged?.(); }}
        locate={id => { onLocateThread?.(id); onClose(); }}
      /> : <>
      <div className="comments-panel__scroll">
        {error && !data ? (
          <p className="comments-panel__notice" role="alert">
            {t('comments.loadError')}{' '}
            <button type="button" className="comments-panel__link" onClick={() => { void refresh(); }}>
              {t('comments.retry')}
            </button>
          </p>
        ) : !data ? (
          <p className="comments-panel__notice">{t('comments.loading')}</p>
        ) : visibleThreads.length === 0 ? (
          <EmptyState
            icon={<MessageSquare size={20} aria-hidden="true" />}
            title={t('comments.emptyTitle')}
            description={t('comments.emptyBody')}
          />
        ) : (
          <ol className="comments-panel__threads" onKeyDown={onThreadsKeyDown}>
            {visibleThreads.map(thread => (
              <li
                key={thread.id}
                id={`comment-thread-${thread.id}`}
                className={`comments-panel__thread${thread.resolved_at ? ' comments-panel__thread--resolved' : ''}${flashThreadId === thread.id ? ' comments-panel__thread--flash' : ''}`}
              >
                {renderComment(thread, true)}
                {thread.replies.length > 0 && (
                  <ol className="comments-panel__replies">
                    {thread.replies.map(reply => (
                      <li key={reply.id}>{renderComment(reply, false)}</li>
                    ))}
                  </ol>
                )}
                {replyTo === thread.id && data.can_comment && (
                  <div className="comments-panel__reply-box">
                    <Composer
                      participants={data.participants}
                      placeholder={t('comments.replyPlaceholder')}
                      submitLabel={t('comments.reply')}
                      autoFocus
                      onCancel={() => setReplyTo(null)}
                      onSubmit={async (body, mentionUserIds) => {
                        await mutate(() => apiRequest(`/api/pad/${padId}/comments`, {
                          method: 'POST',
                          body: { body, parent_id: thread.id, mention_user_ids: mentionUserIds },
                        }));
                        setReplyTo(null);
                      }}
                    />
                  </div>
                )}
              </li>
            ))}
          </ol>
        )}
      </div>

      <footer className="comments-panel__footer" ref={footerRef}>
        {data && data.threads.some(thread => thread.resolved_at) && (
          <label className="comments-panel__show-resolved">
            <input
              type="checkbox"
              checked={showResolved}
              onChange={event => setShowResolved(event.target.checked)}
            />
            <span>{t('comments.showResolved')}</span>
          </label>
        )}
        {data?.can_comment ? (
          <>
            {!highlightDraft && pendingAnchor && (
              <div className="comments-panel__pending-anchor">
                <span className="comments-panel__pending-label">
                  {t('comments.anchorPending')}
                </span>
                <span className="comments-panel__pending-quote">
                  « {plainQuote(pendingAnchor.quote)} »
                </span>
                <IconButton
                  label={t('comments.anchorRemove')}
                  size="sm"
                  onClick={() => onClearPendingAnchor?.()}
                >
                  <X size={13} aria-hidden="true" />
                </IconButton>
              </div>
            )}
            <Composer
              participants={data.participants}
              placeholder={t('comments.placeholder')}
              submitLabel={t('comments.post')}
              onSubmit={async (body, mentionUserIds) => {
                await mutate(() => apiRequest(`/api/pad/${padId}/comments`, {
                  method: 'POST',
                  body: {
                    body,
                    mention_user_ids: mentionUserIds,
                    ...(!highlightDraft && pendingAnchor ? {
                      anchor_quote: pendingAnchor.quote,
                      anchor_prefix: pendingAnchor.prefix,
                      anchor_suffix: pendingAnchor.suffix,
                      anchor_start: pendingAnchor.start,
                      anchor_end: pendingAnchor.end,
                    } : {}),
                  },
                }));
                onClearPendingAnchor?.();
              }}
            />
          </>
        ) : data ? (
          <p className="comments-panel__notice">{t('comments.readOnly')}</p>
        ) : null}
      </footer>
      </>}
    </section>
  );
};

export default CommentsPanel;
