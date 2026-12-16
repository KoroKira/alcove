/**
 * Guest page (issue #63) — where a guest share link lands.
 *
 * Rendered instead of the full app (see index.tsx): no account, no
 * sidebar, no canvas editor (canvas pads render read-only, shapes
 * included, through the lazy GuestCanvasView chunk). The token comes
 * from the URL fragment
 * (``/guest#<token>``, see lib/guestLink) and travels to the API in
 * the ``X-Share-Token`` header. A viewer link reads the pad and its
 * comment threads; a commenter link also posts under a typed display
 * name. Folder links list the folder's pads first.
 *
 * Content is rendered read-only per pad type from the resolve payload:
 * document markdown (sanitized), canvas shapes in a view-mode
 * Excalidraw (lazy chunk, text fallback kept for screen readers and
 * chunk failures), kanban columns, gantt tasks, database table, latex
 * source. Matte surfaces, violet kept to the arch mark, the role
 * badge and progress bars.
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { marked } from 'marked';
import { sanitizeMarkdownHtml } from '../lib/markdownSanitize';
import { ArrowLeft, Check, Loader2, MessageSquare } from 'lucide-react';
import {
  apiV1,
  type ApiGuestComment,
  type ApiGuestResolve,
  type ApiPadSummary,
} from '../api/client';
import { parseGuestToken } from '../lib/guestLink';
import { prepareGuestCanvas, type GuestCanvasScene } from '../lib/guestCanvas';
import { applyTheme, loadSavedTheme } from '../themes';
import AlcoveArch from './AlcoveArch';
import './GuestPage.scss';

applyTheme(loadSavedTheme());

type Status = 'loading' | 'ready' | 'invalid' | 'error';

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? (value as Record<string, unknown>) : {};
}
function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}
function asText(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function MarkdownBody({ source }: { source: string }) {
  const html = useMemo(
    () => sanitizeMarkdownHtml(marked.parse(source, { async: false }) as string),
    [source],
  );
  // Sanitized above with DOMPurify, same pipeline as DocumentPad.
  return <div className="guest-page__markdown" dangerouslySetInnerHTML={{ __html: html }} />;
}

type GuestCanvasViewComp = React.ComponentType<{ scene: GuestCanvasScene }>;

/**
 * Canvas pad body: the Excalidraw fork loads lazily, only when a guest
 * opens a canvas pad (issue #34 split, reused). While it downloads —
 * or if the chunk fails, e.g. a stale index.html after a deploy — the
 * text elements in reading order stay visible, so the guest is never
 * left with a blank pad. The same text list remains available under
 * the canvas as the accessible version.
 */
function GuestCanvas({ data, padId }: { data: unknown; padId: string }) {
  const { t } = useTranslation();
  const scene = useMemo(() => prepareGuestCanvas(data), [data]);
  const [View, setView] = useState<GuestCanvasViewComp | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    import('./GuestCanvasView')
      .then(module => { if (!cancelled) setView(() => module.default); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, []);

  if (scene.visibleCount === 0) {
    return <p className="guest-page__muted">{t('guest.emptyPad')}</p>;
  }

  const textList = scene.texts.length > 0 ? (
    <div>
      {scene.texts.map(item => (
        <p key={item.id} className="guest-page__canvas-text">{item.text}</p>
      ))}
    </div>
  ) : null;

  if (!View) {
    return (
      <div>
        <p className="guest-page__muted" role="status">
          {failed ? t('guest.canvasFallback') : t('guest.canvasLoading')}
        </p>
        {textList ?? <p className="guest-page__muted">{t('guest.canvasNoText')}</p>}
      </div>
    );
  }

  return (
    <div>
      <p className="guest-page__muted">{t('guest.canvasNote')}</p>
      {/* Keyed by pad: a folder guest opening another canvas remounts
          with that pad's scene instead of keeping the previous one. */}
      <View key={padId} scene={scene} />
      {textList && (
        <details className="guest-page__canvas-details">
          <summary>{t('guest.canvasTextVersion')}</summary>
          {textList}
        </details>
      )}
    </div>
  );
}

function PadBody({ resolved }: { resolved: ApiGuestResolve }) {
  const { t } = useTranslation();
  const content = resolved.content;
  if (!content) return <p className="guest-page__muted">{t('guest.emptyPad')}</p>;
  const data = asRecord(content.data);

  if (content.pad_type === 'document') {
    const source = asText(data.content);
    if (!source.trim()) return <p className="guest-page__muted">{t('guest.emptyPad')}</p>;
    if (data.format === 'latex') return <pre className="guest-page__pre">{source}</pre>;
    return <MarkdownBody source={source} />;
  }

  if (content.pad_type === 'latex') {
    const source = asText(data.source) || asText(data.content);
    return source.trim()
      ? <pre className="guest-page__pre">{source}</pre>
      : <p className="guest-page__muted">{t('guest.emptyPad')}</p>;
  }

  if (content.pad_type === 'kanban') {
    const columns = asArray(data.columns).map(asRecord);
    if (columns.length === 0) return <p className="guest-page__muted">{t('guest.emptyPad')}</p>;
    return (
      <div className="guest-page__kanban">
        {columns.map((column, index) => {
          const cards = asArray(column.cards).map(asRecord);
          return (
            <section key={asText(column.id) || index} className="guest-page__column">
              <h3>
                {asText(column.title)}
                <span className="guest-page__count">{cards.length}</span>
              </h3>
              {cards.map((card, cardIndex) => (
                <article key={asText(card.id) || cardIndex} className="guest-page__card">
                  <p className="guest-page__card-title">{asText(card.title)}</p>
                  {asText(card.desc) && <p className="guest-page__muted">{asText(card.desc)}</p>}
                  <p className="guest-page__card-meta">
                    {asText(card.priority) && <span>{asText(card.priority)}</span>}
                    {asText(card.dueDate) && <span>{asText(card.dueDate)}</span>}
                    {asArray(card.labels).map(label => (
                      <span key={String(label)}>#{String(label)}</span>
                    ))}
                  </p>
                </article>
              ))}
            </section>
          );
        })}
      </div>
    );
  }

  if (content.pad_type === 'gantt') {
    const tasks = asArray(data.tasks).map(asRecord);
    if (tasks.length === 0) return <p className="guest-page__muted">{t('guest.emptyPad')}</p>;
    return (
      <table className="guest-page__table">
        <thead>
          <tr>
            <th>{t('guest.task')}</th>
            <th>{t('guest.start')}</th>
            <th>{t('guest.end')}</th>
            <th>{t('guest.progress')}</th>
          </tr>
        </thead>
        <tbody>
          {tasks.map((task, index) => {
            const progress = Math.max(0, Math.min(100, Number(task.progress) || 0));
            return (
              <tr key={asText(task.id) || index}>
                <td>{asText(task.name)}</td>
                <td>{asText(task.start)}</td>
                <td>{asText(task.end)}</td>
                <td>
                  <span
                    className="guest-page__progress"
                    role="img"
                    aria-label={t('guest.progressValue', { value: progress })}
                  >
                    <span style={{ width: `${progress}%` }} />
                  </span>
                  {progress}%
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    );
  }

  if (content.pad_type === 'database') {
    const columns = asArray(data.columns).map(asRecord);
    const rows = asArray(data.rows).map(asRecord);
    if (columns.length === 0) return <p className="guest-page__muted">{t('guest.emptyPad')}</p>;
    return (
      <div className="guest-page__table-wrap">
        <table className="guest-page__table">
          <thead>
            <tr>{columns.map((column, index) => (
              <th key={asText(column.id) || index}>{asText(column.name)}</th>
            ))}</tr>
          </thead>
          <tbody>
            {rows.map((row, index) => {
              const cells = asRecord(row.cells);
              return (
                <tr key={asText(row.id) || index}>
                  {columns.map((column, colIndex) => (
                    <td key={asText(column.id) || colIndex}>
                      {asText(cells[asText(column.id)])}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    );
  }

  if (content.pad_type === 'canvas') {
    return <GuestCanvas data={data} padId={content.pad_id} />;
  }

  // Unknown pad type: text elements in reading order, if any. The
  // Excalidraw chunk is never loaded for a type we do not recognise.
  const scene = prepareGuestCanvas(data);
  if (scene.texts.length === 0) {
    return (
      <p className="guest-page__muted">
        {scene.visibleCount > 0 ? t('guest.canvasNoText') : t('guest.emptyPad')}
      </p>
    );
  }
  return (
    <div>
      <p className="guest-page__muted">{t('guest.canvasFallback')}</p>
      {scene.texts.map(item => (
        <p key={item.id} className="guest-page__canvas-text">{item.text}</p>
      ))}
    </div>
  );
}

function CommentItem({ comment }: { comment: ApiGuestComment }) {
  const { t, i18n } = useTranslation();
  const name = comment.author.name || comment.author.username || '?';
  const date = comment.created_at
    ? new Date(comment.created_at).toLocaleString(i18n.language, {
        day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
      })
    : '';
  return (
    <div className="guest-page__comment">
      <span className="guest-page__avatar" aria-hidden="true">
        {name.slice(0, 1).toUpperCase()}
      </span>
      <div>
        <p className="guest-page__comment-meta">
          <strong>{name}</strong>
          {comment.author.guest && (
            <span className="guest-page__guest-badge">{t('guest.guestBadge')}</span>
          )}
          {date && <time dateTime={comment.created_at ?? undefined}>{date}</time>}
          {comment.resolved_at && (
            <span className="guest-page__resolved">
              <Check size={11} aria-hidden="true" /> {t('comments.resolved')}
            </span>
          )}
        </p>
        {comment.anchor_quote && (
          <p className="guest-page__comment-anchor">« {comment.anchor_quote} »</p>
        )}
        <p className="guest-page__comment-body">
          {comment.deleted ? t('comments.deleted') : comment.body}
        </p>
      </div>
    </div>
  );
}

export default function GuestPage() {
  const { t, i18n } = useTranslation();
  const token = useMemo(() => parseGuestToken(window.location), []);
  const [status, setStatus] = useState<Status>('loading');
  const [resolved, setResolved] = useState<ApiGuestResolve | null>(null);
  const [threads, setThreads] = useState<ApiGuestComment[]>([]);
  const [canComment, setCanComment] = useState(false);
  const [guestName, setGuestName] = useState(
    () => window.localStorage.getItem('alcove-guest-name') ?? '',
  );
  const [draft, setDraft] = useState('');
  const [replyTo, setReplyTo] = useState<string | null>(null);
  const [posting, setPosting] = useState(false);
  const [postError, setPostError] = useState('');

  const loadComments = useCallback(async (padId: string) => {
    try {
      const payload = await apiV1.guestComments(token, padId);
      setThreads(payload.threads);
      setCanComment(payload.can_comment);
    } catch {
      // Comments are secondary to the pad itself; a failure here must
      // not blank the page the link was shared for.
      setThreads([]);
      setCanComment(false);
    }
  }, [token]);

  const load = useCallback(async (padId?: string) => {
    setStatus('loading');
    try {
      const payload = await apiV1.resolveShareLink(token, padId);
      setResolved(payload);
      setStatus('ready');
      if (payload.content) await loadComments(payload.content.pad_id);
      else { setThreads([]); setCanComment(false); }
    } catch (error) {
      const httpStatus = (error as { status?: number })?.status;
      setStatus(httpStatus === 404 ? 'invalid' : 'error');
    }
  }, [token, loadComments]);

  useEffect(() => {
    if (!token) { setStatus('invalid'); return; }
    void load();
  }, [token, load]);

  const pad: ApiPadSummary | undefined = resolved?.content
    ? resolved.pads.find(item => item.id === resolved.content?.pad_id) ?? resolved.pads[0]
    : undefined;
  const isFolderList = Boolean(resolved && !resolved.content);

  const post = async () => {
    if (!resolved?.content || !draft.trim() || !guestName.trim() || posting) return;
    setPosting(true);
    setPostError('');
    try {
      window.localStorage.setItem('alcove-guest-name', guestName.trim());
      await apiV1.createGuestComment(token, {
        pad_id: resolved.content.pad_id,
        body: draft.trim(),
        guest_name: guestName.trim(),
        parent_id: replyTo,
      });
      setDraft('');
      setReplyTo(null);
      await loadComments(resolved.content.pad_id);
    } catch {
      setPostError(t('guest.postError'));
    } finally {
      setPosting(false);
    }
  };

  return (
    <main className="guest-page">
      <div className="guest-page__shell">
        <header className="guest-page__header">
          <AlcoveArch size={30} />
          <div className="guest-page__header-text">
            <p className="guest-page__brand">Alcove</p>
            <p className="guest-page__muted">{t('guest.sharedWithYou')}</p>
          </div>
          {resolved && (
            <span className="guest-page__role">
              {t(`share.role.${resolved.role}`)}
            </span>
          )}
        </header>

        {status === 'loading' && (
          <p className="guest-page__state" role="status">
            <Loader2 size={16} className="guest-page__spin" aria-hidden="true" />{' '}
            {t('guest.loading')}
          </p>
        )}

        {status === 'invalid' && (
          <section className="guest-page__state">
            <h1>{t('guest.invalidTitle')}</h1>
            <p>{t('guest.invalidBody')}</p>
          </section>
        )}

        {status === 'error' && (
          <section className="guest-page__state">
            <h1>{t('guest.errorTitle')}</h1>
            <p>{t('guest.errorBody')}</p>
            <button type="button" className="guest-page__primary" onClick={() => void load()}>
              {t('comments.retry')}
            </button>
          </section>
        )}

        {status === 'ready' && resolved && isFolderList && (
          <section>
            <h1 className="guest-page__title">
              {resolved.folder
                ? t('guest.folderTitle', { name: resolved.folder })
                : t('guest.sharedWithYou')}
            </h1>
            {resolved.pads.length === 0 ? (
              <p className="guest-page__muted">{t('guest.emptyFolder')}</p>
            ) : (
              <ul className="guest-page__pad-list">
                {resolved.pads.map(item => (
                  <li key={item.id}>
                    <button
                      type="button"
                      className="guest-page__pad-row"
                      onClick={() => void load(item.id)}
                    >
                      <span>{item.display_name}</span>
                      <span className="guest-page__muted">{item.pad_type}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}

        {status === 'ready' && resolved && !isFolderList && pad && (
          <>
            {resolved.folder && (
              <button
                type="button"
                className="guest-page__back"
                onClick={() => void load()}
              >
                <ArrowLeft size={14} aria-hidden="true" /> {resolved.folder}
              </button>
            )}
            <h1 className="guest-page__title">{pad.display_name}</h1>
            <p className="guest-page__muted guest-page__meta">
              {pad.updated_at && t('guest.updatedOn', {
                date: new Date(pad.updated_at).toLocaleDateString(i18n.language),
              })}
              {' · '}
              {resolved.role === 'commenter' ? t('guest.canComment') : t('guest.readOnly')}
            </p>
            <article className="guest-page__body">
              <PadBody resolved={resolved} />
            </article>

            <section className="guest-page__comments" aria-label={t('comments.title')}>
              <h2>
                <MessageSquare size={15} aria-hidden="true" /> {t('comments.title')}
              </h2>
              {threads.length === 0 ? (
                <p className="guest-page__muted">{t('guest.noComments')}</p>
              ) : (
                threads.map(thread => (
                  <div key={thread.id} className="guest-page__thread">
                    <CommentItem comment={thread} />
                    <div className="guest-page__replies">
                      {thread.replies.map(reply => (
                        <CommentItem key={reply.id} comment={reply} />
                      ))}
                    </div>
                    {canComment && (
                      <button
                        type="button"
                        className="guest-page__reply"
                        onClick={() => setReplyTo(replyTo === thread.id ? null : thread.id)}
                      >
                        {t('comments.reply')}
                      </button>
                    )}
                  </div>
                ))
              )}

              {canComment ? (
                <form
                  className="guest-page__composer"
                  onSubmit={event => { event.preventDefault(); void post(); }}
                >
                  {replyTo && (
                    <p className="guest-page__muted">
                      {t('guest.replying')}{' '}
                      <button
                        type="button"
                        className="guest-page__reply"
                        onClick={() => setReplyTo(null)}
                      >
                        {t('comments.cancel')}
                      </button>
                    </p>
                  )}
                  <label>
                    <span>{t('guest.nameLabel')}</span>
                    <input
                      value={guestName}
                      maxLength={80}
                      onChange={event => setGuestName(event.target.value)}
                      placeholder={t('guest.namePlaceholder')}
                      autoComplete="name"
                    />
                  </label>
                  <label>
                    <span>{t('guest.commentLabel')}</span>
                    <textarea
                      value={draft}
                      rows={3}
                      maxLength={4000}
                      onChange={event => setDraft(event.target.value)}
                      placeholder={t('guest.commentPlaceholder')}
                    />
                  </label>
                  {postError && <p className="guest-page__error" role="alert">{postError}</p>}
                  <button
                    type="submit"
                    className="guest-page__primary"
                    disabled={!draft.trim() || !guestName.trim() || posting}
                  >
                    {posting ? t('guest.posting') : t('comments.post')}
                  </button>
                </form>
              ) : (
                <p className="guest-page__muted">{t('guest.readOnlyComments')}</p>
              )}
            </section>
          </>
        )}

        <footer className="guest-page__footer">
          <a href="/">{t('guest.openAlcove')}</a>
        </footer>
      </div>
    </main>
  );
}
