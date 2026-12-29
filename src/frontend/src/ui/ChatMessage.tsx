/**
 * Single message bubble for agentic RAG chat — sub-queries strip, [[N]]
 * citations, numbered Sources drawer, follow-up pills, and the bottom action
 * row (Add to notebook / Insert into pad). Shared between AIPanel's RAG tab
 * and the full-page ChatView so both surfaces render identically.
 */
import React from 'react';
import { useTranslation } from 'react-i18next';
import { Play, BookmarkPlus, ArrowDownToLine, Sigma, Check, Loader } from 'lucide-react';
import { Message, analyzeCitations, renderChatContent, aiProvenanceMarkdown } from '../lib/chatTypes';
import { AiProvenanceLine } from './AiTransparency';

interface Props {
  msg: Message;
  index: number;
  isLast: boolean;
  streaming: boolean;
  onFollowup: (q: string) => void;
  onAddToNotebook: (msg: Message) => Promise<string>;
  onInsertContent?: (content: string) => void;
  /** Persist the human-review trace (#255); absent when the
   *  conversation is not saved yet. */
  onMarkReviewed?: (index: number, reviewed: boolean) => void;
}

function ChatMessageView({
  msg, index, isLast, streaming, onFollowup, onAddToNotebook, onInsertContent, onMarkReviewed,
}: Props) {
  const { t } = useTranslation();

  const [save, setSave] = React.useState<{ busy?: boolean; id?: string; failed?: boolean }>({});
  const scrollToSource = (n: number) => {
    const el = document.getElementById(`rag-src-${index}-${n}`);
    if (!el) return;
    el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    el.classList.add('ai-msg__source--flash');
    setTimeout(() => el.classList.remove('ai-msg__source--flash'), 1400);
  };

  const citations = msg.role === 'assistant'
    ? analyzeCitations(msg.content, msg.sources)
    : { verifiable: false, valid: [] as number[], invalid: [] as number[] };
  const knownSources = citations.verifiable
    ? new Set((msg.sources ?? []).map(s => s.n).filter((n): n is number => typeof n === 'number'))
    : undefined;
  const settled = !(streaming && isLast);
  const citationWarning = !citations.verifiable || !settled || msg.content.trim() === ''
    ? null
    : citations.invalid.length > 0
      ? t('ai.citationInvalid')
      : citations.valid.length === 0
        ? t('ai.citationNone')
        : null;

  return (
    <div className={`ai-msg ai-msg--${msg.role}`}>
      <div className="ai-msg__role">
        {msg.role === 'user' ? t('ai.you') : t('ai.assistant')}
      </div>
      {msg.role === 'assistant' && msg.steps && msg.steps.length > 0 ? (
        <details className="ai-msg__subqueries">
          <summary>
            <Sigma size={11} />
            {' '}{msg.steps.every(s => s.status === 'done')
              ? t('ai.thoughtDone')
              : t('ai.thoughtRunning')}
          </summary>
          <ul className="ai-msg__steps">
            {msg.steps.map(s => (
              <li key={s.id} className={`ai-msg__step ai-msg__step--${s.status}`}>
                {s.status === 'done' ? <Check size={11} /> : <Loader size={11} className="ai-spin" />}
                <span className="ai-msg__step-label">{s.label}</span>
                {s.detail && <span className="ai-msg__step-detail">{s.detail}</span>}
              </li>
            ))}
            {msg.subqueries && msg.subqueries.length > 0 && (
              <li className="ai-msg__step-subqueries">
                {msg.subqueries.map((s, j) => <div key={j}>{s}</div>)}
              </li>
            )}
          </ul>
        </details>
      ) : msg.role === 'assistant' && msg.subqueries && msg.subqueries.length > 0 && (
        <details className="ai-msg__subqueries">
          <summary>
            <Sigma size={11} />
            {' '}{msg.subqueries.length} {t('ai.ragSubqueriesLabel')}
          </summary>
          <ul>
            {msg.subqueries.map((s, j) => <li key={j}>{s}</li>)}
          </ul>
        </details>
      )}
      {msg.content === '' && streaming && isLast ? (
        <div className="ai-msg__thinking"><span /><span /><span /></div>
      ) : (
        <>
          <div className="ai-msg__content">
            {msg.role === 'assistant'
              ? renderChatContent(msg.content, { onCite: scrollToSource, knownSources })
              : msg.content}
          </div>
          {citationWarning && <div className="ai-msg__citation-warning" role="note">{citationWarning}</div>}
          <AiProvenanceLine
            msg={msg}
            {...(onMarkReviewed
              ? { onMarkReviewed: (reviewed: boolean) => onMarkReviewed(index, reviewed) }
              : {})}
          />
          {msg.role === 'assistant' && msg.sources && msg.sources.length > 0 && (
            <div className="ai-msg__sources ai-msg__sources--numbered">
              <div className="ai-msg__sources-label">
                {t('ai.sources')} · {msg.sources.length}
              </div>
              {msg.sources.map((s, j) => {
                const excerptShort = s.chunk_text
                  ? (s.chunk_text.length > 500
                    ? s.chunk_text.slice(0, 500).trimEnd() + '…'
                    : s.chunk_text)
                  : '';
                return (
                  <div
                    key={`${s.pad_id}-${s.n ?? j}`}
                    id={`rag-src-${index}-${s.n ?? j + 1}`}
                    className="ai-msg__source"
                  >
                    <div className="ai-msg__source-head">
                      {s.n !== undefined && (
                        <span className="ai-msg__source-n">{s.n}</span>
                      )}
                      <a
                        className="ai-msg__source-title"
                        href={
                          s.timestamp_seconds != null
                            ? `/pad/${s.pad_id}?t=${s.timestamp_seconds}`
                            : `/pad/${s.pad_id}`
                        }
                        target="_blank"
                        rel="noreferrer"
                      >
                        {s.pad_name}
                      </a>
                      {s.timestamp_label && (
                        <a
                          className="ai-msg__source-ts"
                          href={`/pad/${s.pad_id}?t=${s.timestamp_seconds ?? 0}`}
                          target="_blank"
                          rel="noreferrer"
                          title={t('ai.ragOpenAtTime')}
                        >
                          <Play size={9} /> {s.timestamp_label}
                        </a>
                      )}
                      <span className="ai-msg__source-score">
                        {Math.round(s.score * 100)}%
                      </span>
                    </div>
                    {excerptShort && (
                      <div className="ai-msg__source-excerpt">{excerptShort}</div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
          {msg.role === 'assistant' && msg.followups && msg.followups.length > 0 && (
            <div className="ai-msg__followups">
              <div className="ai-msg__followups-label">
                {t('ai.ragFollowups')}
              </div>
              <div className="ai-msg__followups-list">
                {msg.followups.map((f, j) => (
                  <button
                    key={j}
                    className="ai-msg__followup"
                    onClick={() => onFollowup(f)}
                    disabled={streaming}
                  >
                    {f}
                  </button>
                ))}
              </div>
            </div>
          )}
          {msg.role === 'assistant' && msg.content && (
            <div className="ai-msg__actions">
              {settled && citations.valid.length > 0 && !citations.invalid.length && (
                save.id ? <a href={`/pad/${save.id}`}>{t('chatFilters.open')}</a> : (
                  <button className="ai-msg__action-btn chat-save" disabled={save.busy}
                    onClick={async () => {
                      setSave({ busy: true });
                      try { setSave({ id: await onAddToNotebook(msg) }); }
                      catch { setSave({ failed: true }); }
                    }}>
                    <BookmarkPlus size={11} />
                    {' '}{t(save.failed ? 'chatFilters.retry' : 'chatFilters.save')}
                  </button>
                )
              )}
              {onInsertContent && (
                <button
                  className="ai-msg__action-btn"
                  onClick={() => onInsertContent(msg.content + aiProvenanceMarkdown(msg))}
                  title={t('ai.insertIntoPad')}
                >
                  <ArrowDownToLine size={11} /> {t('ai.insertIntoPad')}
                </button>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}

// Settled messages must not re-render while the user types the next
// question or the next answer streams (fluidity lot 2026-12-20).
// Parents pass stable callbacks; msg identity only changes for the
// message actually being streamed or edited.
const ChatMessage = React.memo(ChatMessageView);
export default ChatMessage;
