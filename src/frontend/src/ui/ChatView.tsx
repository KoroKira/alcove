/**
 * Full-page AI Chat view (chantier #16, 2026-08-20) — Recall's `/chat` is its
 * own route with a ChatGPT-style history sidebar, not a tab buried in a
 * narrow side panel. This mirrors that: a dedicated overlay (same mounting
 * pattern as GraphView) with conversation history on the left and the
 * agentic RAG chat (from AIPanel's RAG tab, same `agenticRagChat` engine and
 * `ChatMessage` renderer) on the right.
 *
 * Conversations persist via /api/ai/conversations: {role, content} plus,
 * for assistant answers, the AI provenance and cited-source references
 * (#255, no chunk excerpts). Follow-ups and reasoning steps stay
 * live-only; answers persisted before provenance existed reload with an
 * explicit "details not recorded" marking instead of invented metadata.
 */
import React, { useState, useRef, useEffect, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { X, Plus, MessageSquare, Trash2, Pencil, Search } from 'lucide-react';
import { useOllamaModels, isEmbeddingModel, pickChatModel } from '../hooks/useOllama';
import { agenticRagChat } from '../lib/rag';
import { Message, newAiProvenance, serializeMessageForPersistence, aiProvenanceMarkdown } from '../lib/chatTypes';
import { markMessageReviewed } from '../lib/aiReview';
import { compareText, textValue } from '../lib/textValue';
import { getActivePersonaInstructions } from '../lib/personas';
import { createChunkCoalescer } from '../lib/streamCoalesce';
import ChatMessage from './ChatMessage';
import { AiInteractionNotice } from './AiTransparency';
import PromptExamples from './PromptExamples';
import PersonaPicker from './PersonaPicker';
import './AIPanel.scss'; // ai-msg__* / ai-panel__empty rules — shared with ChatMessage
import './ChatView.scss';
import { pressable } from '../lib/a11y';
import { apiFetch } from '../api/client';
import { useConfirm, useToast } from './primitives';

interface ConvSummary {
  id: string;
  title: string;
  message_count: number;
  updated_at: string;
}

interface Props {
  onClose: () => void;
}

const SAVED_MODEL_KEY = 'pad-ws-ai-model';

/** Section label: "Aujourd'hui" / "Hier" / weekday+date / full date —
 * mirrors Dashboard.tsx's sectionLabel so the two surfaces read the same. */
function sectionLabel(iso: string, t: (k: string) => string, language: string): string {
  const d = new Date(iso);
  const day = new Date(d); day.setHours(0, 0, 0, 0);
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const yesterday = new Date(today); yesterday.setDate(yesterday.getDate() - 1);
  if (day.getTime() === today.getTime()) return t('dashboard.today');
  if (day.getTime() === yesterday.getTime()) return t('dashboard.yesterday');
  const sameYear = d.getFullYear() === today.getFullYear();
  return d.toLocaleDateString(language, sameYear
    ? { weekday: 'long', day: 'numeric', month: 'long' }
    : { day: 'numeric', month: 'long', year: 'numeric' });
}

function groupByDate(convs: ConvSummary[]): [string, ConvSummary[]][] {
  const groups = new Map<string, ConvSummary[]>();
  for (const c of convs) {
    const key = textValue(c.updated_at).slice(0, 10);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(c);
  }
  return Array.from(groups.entries()).sort((a, b) => compareText(b[0], a[0]));
}

export default function ChatView({ onClose }: Props) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language.startsWith('fr') ? 'fr' : 'en';
  const { chatModelNames: models, defaultModel } = useOllamaModels();
  const [model, setModel] = useState<string>(() => localStorage.getItem(SAVED_MODEL_KEY) ?? defaultModel);
  useEffect(() => {
    if (!localStorage.getItem(SAVED_MODEL_KEY) && defaultModel) setModel(defaultModel);
  }, [defaultModel]);
  useEffect(() => {
    const preferred = !model || isEmbeddingModel(model) ? defaultModel : model;
    const usable = pickChatModel(models, preferred);
    if (usable && usable !== model) {
      setModel(usable);
      localStorage.setItem(SAVED_MODEL_KEY, usable);
    }
  }, [models, model, defaultModel]);

  const [conversations, setConversations] = useState<ConvSummary[]>([]);
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [activeTitle, setActiveTitle] = useState<string>(t('ai.convNew'));
  const [messages, setMessages] = useState<Message[]>([]);
  const [query, setQuery] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [historyFilter, setHistoryFilter] = useState('');
  const bottomRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  const loadConversations = useCallback(async () => {
    try {
      const r = await apiFetch('/api/ai/conversations');
      const d = await r.json();
      setConversations(d.conversations || []);
    } catch { /* offline — non-fatal */ }
  }, []);

  useEffect(() => { loadConversations(); }, [loadConversations]);
  // Follow the stream only when the reader is already at the bottom:
  // a smooth scrollIntoView per chunk fought anyone scrolling up to
  // re-read an earlier answer (fluidity lot 2026-12-20).
  useEffect(() => {
    const el = bottomRef.current;
    const scroller = el?.parentElement;
    if (!el || !scroller) return;
    const nearBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 240;
    if (nearBottom) el.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  // Persist the current thread once streaming settles (debounced), same
  // pattern as AIPanel's plain chat tab. Only role+content survive — see
  // the file-level scope-boundary note above.
  useEffect(() => {
    if (streaming || messages.length === 0) return;
    const timer = setTimeout(async () => {
      const payload = messages.map(serializeMessageForPersistence);
      try {
        if (activeConvId) {
          await apiFetch(`/api/ai/conversations/${activeConvId}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ messages: payload }),
          });
        } else {
          const r = await apiFetch('/api/ai/conversations', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ messages: payload }),
          });
          const d = await r.json();
          if (d.id) { setActiveConvId(d.id); setActiveTitle(d.title); }
        }
        loadConversations();
      } catch { /* offline — keep local copy */ }
    }, 1200);
    return () => clearTimeout(timer);
  }, [messages, streaming, activeConvId, loadConversations]);

  const newConversation = useCallback(() => {
    setMessages([]);
    setActiveConvId(null);
    setActiveTitle(t('ai.convNew'));
  }, [t]);

  const loadConversation = useCallback(async (id: string) => {
    try {
      const r = await apiFetch(`/api/ai/conversations/${id}`);
      const d = await r.json();
      setMessages((d.messages || []) as Message[]);
      setActiveConvId(id);
      setActiveTitle(d.title || t('ai.convNew'));
    } catch { /* ignore */ }
  }, [t]);

  const confirm = useConfirm();
  const { toast } = useToast();
  const deleteConversation = useCallback(async (id: string, title: string) => {
    const confirmed = await confirm({
      title: t('ai.convDeleteTitle', { title }),
      message: t('ai.convDeleteMessage'),
      confirmLabel: t('ai.convDelete'),
      danger: true,
    });
    if (!confirmed) return;
    try {
      const r = await apiFetch(`/api/ai/conversations/${id}`, { method: 'DELETE' });
      // apiFetch resolves on HTTP errors: only claim success on a real ok.
      if (!r.ok) throw new Error(`delete failed (${r.status})`);
      if (id === activeConvId) newConversation();
      loadConversations();
      toast({ message: t('ai.convDeleted'), tone: 'success' });
    } catch {
      toast({ message: t('ai.convDeleteFailed'), tone: 'error' });
    }
  }, [t, confirm, toast, activeConvId, newConversation, loadConversations]);

  const renameConversation = useCallback(async (id: string, current: string) => {
    const title = window.prompt(t('ai.convRename'), current);
    if (title === null || !title.trim()) return;
    try {
      await apiFetch(`/api/ai/conversations/${id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: title.trim() }),
      });
      if (id === activeConvId) setActiveTitle(title.trim());
      loadConversations();
    } catch { /* ignore */ }
  }, [t, activeConvId, loadConversations]);

  // Traceable human review (#255): server stamps who/when on the
  // persisted message; local state mirrors the returned provenance.
  const messagesRef = useRef(messages);
  messagesRef.current = messages;
  const activeConvIdRef = useRef(activeConvId);
  activeConvIdRef.current = activeConvId;
  const handleMarkReviewed = useCallback(async (index: number, reviewed: boolean) => {
    const msg = messagesRef.current[index];
    const convId = activeConvIdRef.current;
    if (!convId || !msg) return;
    try {
      const provenance = await markMessageReviewed(convId, msg, index, reviewed);
      setMessages(prev => prev.map((m, i) => (i === index ? { ...m, provenance } : m)));
    } catch { /* keep the unmarked state rather than faking a trace */ }
  }, []);

  const patchLast = (patch: Partial<Message>) => {
    setMessages(prev => {
      const copy = [...prev];
      const last = copy[copy.length - 1];
      if (!last) return prev;
      copy[copy.length - 1] = { ...last, ...patch };
      return copy;
    });
  };

  const send = useCallback(async (override?: string) => {
    const q = (override ?? query).trim();
    if (!q || streaming) return;
    setQuery('');
    setMessages(prev => [...prev, { role: 'user', content: q }]);
    setStreaming(true);
    const provenance = newAiProvenance(model);
    setMessages(prev => [...prev, {
      role: 'assistant', content: '', sources: [], subqueries: [], followups: [], provenance,
    }]);

    const ctrl = new AbortController();
    abortRef.current = ctrl;

    const coalescer = createChunkCoalescer((text) => {
      setMessages(prev => {
        const copy = [...prev];
        const last = copy[copy.length - 1];
        if (!last) return prev;
        copy[copy.length - 1] = { ...last, content: last.content + text };
        return copy;
      });
    });
    try {
      await agenticRagChat(model, q, {
        onSubqueries: (items) => patchLast({ subqueries: items }),
        onSteps: (items) => patchLast({ steps: items }),
        onSources: (items) => patchLast({ sources: items }),
        onChunk: (chunk) => coalescer.push(chunk),
        onFollowups: (items) => patchLast({ followups: items }),
      }, { lang, signal: ctrl.signal, personaInstructions: getActivePersonaInstructions() });
      coalescer.flushNow();
      patchLast({ provenance: { ...provenance, generatedAt: new Date().toISOString() } });
    } catch (e) {
      coalescer.flushNow();
      if ((e as Error)?.name !== 'AbortError') {
        patchLast({ content: (e as Error)?.message || t('ai.error'), provenance: undefined });
      }
    } finally {
      setStreaming(false);
      abortRef.current = null;
    }
  }, [query, streaming, model, lang, t]);

  const sendRef = useRef(send);
  sendRef.current = send;
  const handleFollowup = useCallback((q: string) => { void sendRef.current(q); }, []);

  const handleAddToNotebook = useCallback(async (msg: Message) => {
    const current = messagesRef.current;
    const idx = current.indexOf(msg);
    const prev = idx > 0 ? current[idx - 1] : null;
    const question = prev?.role === 'user' ? prev.content : '';
    const now = new Date().toISOString().slice(0, 10);
    const title = question ? question.slice(0, 60) + (question.length > 60 ? '…' : '') : t('ai.chatTitle', { date: now });
    const parts: string[] = [];
    if (question) parts.push(`# ${title}\n\n> ${question}\n`);
    parts.push(msg.content.trim());
    parts.push(aiProvenanceMarkdown(msg));
    if (msg.sources && msg.sources.length) {
      parts.push(`\n\n---\n\n## ${t('ai.notebookSources')}\n`);
      msg.sources.forEach((s, i) => {
        const label = `[[${s.pad_name}]]`;
        const ts = s.timestamp_label ? ` — ▶ ${s.timestamp_label}` : '';
        const excerpt = (s.chunk_text || '').replace(/\n/g, '\n> ');
        parts.push(`${s.n ?? i + 1}. ${label}${ts}\n\n> ${excerpt}\n`);
      });
    }
    try {
      const resp = await apiFetch('/api/pad/new', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pad_type: 'document', display_name: title, content: parts.join('\n') }),
      });
      const data = await resp.json();
      if (data?.id) window.open(`/pad/${data.id}`, '_blank');
    } catch { /* noise not worth wiring a toast for this button */ }
  }, [t]);

  const filteredConvs = historyFilter.trim()
    ? conversations.filter(c => c.title.toLowerCase().includes(historyFilter.toLowerCase()))
    : conversations;
  const grouped = groupByDate(filteredConvs);

  return (
    <div className="chatview-overlay">
      <aside className="chatview-sidebar">
        <div className="chatview-sidebar__top">
          <button className="chatview-sidebar__close" onClick={onClose} title={t('pomodoro.close')}>
            <X size={15} />
          </button>
          <button className="chatview-sidebar__new" onClick={newConversation}>
            <Plus size={13} /> {t('ai.convNew')}
          </button>
        </div>
        <div className="chatview-sidebar__search">
          <Search size={12} />
          <input
            placeholder={t('ai.ragInputPlaceholder')}
            value={historyFilter}
            onChange={e => setHistoryFilter(e.target.value)}
          />
        </div>
        <div className="chatview-sidebar__list">
          {grouped.length === 0 && (
            <div className="chatview-sidebar__empty">{t('ai.convEmpty')}</div>
          )}
          {grouped.map(([dateKey, convs]) => (
            <div key={dateKey} className="chatview-sidebar__group">
              <div className="chatview-sidebar__group-label">{sectionLabel(dateKey, t, i18n.language)}</div>
              {convs.map(c => (
                <div
                  key={c.id}
                  className={`chatview-sidebar__item${c.id === activeConvId ? ' active' : ''}`}
                  onClick={() => loadConversation(c.id)}
                >
                  <MessageSquare size={12} className="chatview-sidebar__item-icon" />
                  <span
                    className="chatview-sidebar__item-title"
                    {...pressable(() => loadConversation(c.id))}
                    aria-current={c.id === activeConvId ? 'true' : undefined}
                  >{c.title}</span>
                  <button
                    className="chatview-sidebar__item-action"
                    onClick={e => { e.stopPropagation(); renameConversation(c.id, c.title); }}
                    title={t('ai.convRename')}
                  >
                    <Pencil size={11} />
                  </button>
                  <button
                    className="chatview-sidebar__item-action chatview-sidebar__item-action--danger"
                    onClick={e => { e.stopPropagation(); deleteConversation(c.id, c.title); }}
                    title={t('ai.convDelete')}
                  >
                    <Trash2 size={11} />
                  </button>
                </div>
              ))}
            </div>
          ))}
        </div>
      </aside>

      <main className="chatview-main">
        <div className="chatview-main__header">
          <div className="chatview-main__title">{activeTitle}</div>
          <PersonaPicker />
          <select
            className="chatview-main__model"
            value={model}
            onChange={e => { setModel(e.target.value); localStorage.setItem(SAVED_MODEL_KEY, e.target.value); }}
            disabled={!models.length}
          >
            {models.length === 0
              ? <option value={defaultModel}>{defaultModel}</option>
              : models.map(m => <option key={m} value={m}>{m}</option>)}
          </select>
        </div>

        <AiInteractionNotice model={model} />
        <div className="chatview-main__messages">
          {messages.length === 0 && (
            <div className="ai-panel__empty-guided">
              <p className="ai-panel__empty-title">{t('ai.ragPlaceholder')}</p>
              <PromptExamples
                label={t('ai.examplesLabel')}
                examples={[t('ai.exampleRag1'), t('ai.exampleRag2'), t('ai.exampleRag3')]}
                onPick={example => { setQuery(example); inputRef.current?.focus(); }}
              />
            </div>
          )}
          {messages.map((msg, i) => (
            <ChatMessage
              key={i}
              msg={msg}
              index={i}
              isLast={i === messages.length - 1}
              streaming={streaming}
              onFollowup={handleFollowup}
              onAddToNotebook={handleAddToNotebook}
              {...(activeConvId ? { onMarkReviewed: handleMarkReviewed } : {})}
            />
          ))}
          <div ref={bottomRef} />
        </div>

        <div className="chatview-main__input-area">
          <textarea
            ref={inputRef}
            className="chatview-main__input"
            placeholder={t('ai.ragInputPlaceholder')}
            value={query}
            onChange={e => setQuery(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } }}
            rows={1}
          />
          <button
            className="chatview-main__send"
            onClick={() => { if (streaming) { abortRef.current?.abort(); setStreaming(false); } else { send(); } }}
            disabled={!streaming && !query.trim()}
          >
            {streaming ? '■' : t('ai.send')}
          </button>
        </div>
      </main>
    </div>
  );
}
