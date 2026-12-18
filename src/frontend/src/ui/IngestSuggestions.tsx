/**
 * Ingest suggestions (lot B) — the Recall keep/discard moment, at ingest.
 *
 * As soon as a capture/ingest is previewed, Alcove proposes:
 *   1. suggested questions, kept/discarded one by one before they enter
 *      the FSRS review queue;
 *   2. auto-tags (user's own vocabulary from the backend + local-model
 *      proposals), shown as chips the user accepts or drops;
 *   3. a folder, when a nearby cluster already exists, with the
 *      neighbouring pads that justify it.
 *
 * Suggestions only: nothing is applied here. The parent receives the
 * current selection and applies it at pad creation, so creating the pad
 * is the explicit validation. The folder additionally needs its own
 * accept toggle (moving a pad is a stronger gesture than a tag chip).
 * Generation is best-effort: without a local model, backend tags/folder
 * still show and the questions section says so honestly.
 */
import React, { useEffect, useRef, useState } from 'react';
import { Check, FolderOpen, Inbox, Loader2, Tag, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { apiFetch } from '../api/client';
import { newAiProvenance, type AiProvenance } from '../lib/chatTypes';
import { AiOutputMark } from './AiTransparency';
import './IngestSuggestions.scss';

export interface IngestSelection {
  tags: string[];
  cards: { question: string; answer: string }[];
  folder: string | null;
  /** Provenance of the model-generated cards/tags (#255), persisted
   *  with the cards the user keeps. */
  aiProvenance?: AiProvenance;
}

interface TagSuggestion { tag: string; reason: string }
interface Neighbour { pad_id: string; title: string; folder?: string | null; similarity: number; basis: string }
interface BackendSuggestions {
  folder: { folder: string; is_new: boolean; support: number } | null;
  tags: TagSuggestion[];
  neighbours: Neighbour[];
  basis: string | null;
}

interface Props {
  title: string;
  markdown: string;
  lang: 'fr' | 'en';
  /** Capture flow: exclude the just-created pad from its own neighbours. */
  excludePadId?: string;
  onChange: (selection: IngestSelection) => void;
}

export default function IngestSuggestions({ title, markdown, lang, excludePadId, onChange }: Props) {
  const { t } = useTranslation();
  const [backend, setBackend] = useState<BackendSuggestions | null>(null);
  const [backendDone, setBackendDone] = useState(false);
  const [tags, setTags] = useState<TagSuggestion[]>([]);
  const [acceptedTags, setAcceptedTags] = useState<Set<string>>(new Set());
  const [cards, setCards] = useState<{ question: string; answer: string }[]>([]);
  const [keptCards, setKeptCards] = useState<Set<number>>(new Set());
  const [cardsState, setCardsState] = useState<'loading' | 'ready' | 'unavailable'>('loading');
  const [folderAccepted, setFolderAccepted] = useState(false);
  const [aiProvenance, setAiProvenance] = useState<AiProvenance | undefined>(undefined);
  const startedFor = useRef<string>('');

  useEffect(() => {
    const key = `${title}\n${markdown.length}`;
    if (startedFor.current === key) return;
    startedFor.current = key;
    let cancelled = false;

    // Folder/cluster + vocabulary tags from the server (read-only).
    apiFetch('/api/ingest/suggestions', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title, markdown: markdown.slice(0, 20000), exclude_pad_id: excludePadId ?? null }),
    })
      .then(async (resp) => {
        if (!resp.ok) throw new Error(String(resp.status));
        return resp.json() as Promise<BackendSuggestions>;
      })
      .then((data) => {
        if (cancelled) return;
        setBackend(data);
        setTags((prev) => mergeTags(data.tags, prev));
        setAcceptedTags((prev) => new Set([...prev, ...data.tags.map((s) => s.tag)]));
      })
      .catch(() => { /* advisory only: no folder/tags from the server */ })
      .finally(() => { if (!cancelled) setBackendDone(true); });

    // Suggested questions + model tags from the local model, in parallel.
    (async () => {
      try {
        const [{ suggestTags, generateFlashcards }, { resolveAvailableChatModel }, { parseFlashcards }] =
          await Promise.all([
            import('../lib/aiPrompts'),
            import('../hooks/useOllama'),
            import('../lib/flashcards'),
          ]);
        const model = await resolveAvailableChatModel(
          localStorage.getItem('pad-ws-ai-model') || undefined,
        );
        const [modelTags, rawCards] = await Promise.all([
          suggestTags(model, markdown, title, lang).catch(() => [] as string[]),
          generateFlashcards(model, markdown, lang).catch(() => ''),
        ]);
        if (cancelled) return;
        setAiProvenance(newAiProvenance(model));
        const aiTags = modelTags.map((tag) => ({ tag, reason: 'ai' }));
        setTags((prev) => mergeTags(prev, aiTags));
        setAcceptedTags((prev) => new Set([...prev, ...aiTags.map((s) => s.tag)]));
        const parsed = parseFlashcards(rawCards);
        setCards(parsed);
        setKeptCards(new Set(parsed.map((_, i) => i)));
        setCardsState(parsed.length ? 'ready' : 'unavailable');
      } catch {
        if (!cancelled) setCardsState('unavailable');
      }
    })();

    return () => { cancelled = true; };
  }, [title, markdown, lang, excludePadId]);

  useEffect(() => {
    onChange({
      tags: tags.filter((s) => acceptedTags.has(s.tag)).map((s) => s.tag),
      cards: cards.filter((_, i) => keptCards.has(i)),
      folder: folderAccepted && backend?.folder ? backend.folder.folder : null,
      ...(aiProvenance ? { aiProvenance } : {}),
    });
  }, [tags, acceptedTags, cards, keptCards, folderAccepted, backend, aiProvenance, onChange]);

  const toggleTag = (tag: string) => setAcceptedTags((prev) => {
    const next = new Set(prev);
    if (next.has(tag)) next.delete(tag); else next.add(tag);
    return next;
  });
  const toggleCard = (index: number) => setKeptCards((prev) => {
    const next = new Set(prev);
    if (next.has(index)) next.delete(index); else next.add(index);
    return next;
  });

  const folder = backend?.folder ?? null;
  const neighbours = backend?.neighbours ?? [];
  const nothingYet = backendDone && cardsState !== 'loading'
    && !folder && tags.length === 0 && cards.length === 0;

  return (
    <section className="ingest-suggest" aria-label={t('addFromLink.suggestTitle')}>
      <div className="ingest-suggest__head">
        <Inbox size={14} aria-hidden="true" />
        <span>{t('addFromLink.suggestTitle')}</span>
        <span className="ingest-suggest__hint">{t('addFromLink.suggestHint')}</span>
      </div>

      {folder && (
        <div className="ingest-suggest__folder">
          <FolderOpen size={14} aria-hidden="true" />
          <span className="ingest-suggest__folder-text">
            {t(folder.is_new ? 'addFromLink.suggestFolderNew' : 'addFromLink.suggestFolder', {
              folder: folder.folder,
            })}
            <span className="ingest-suggest__neighbours">{t('ai.automaticSuggestion')}</span>
            {neighbours.length > 0 && (
              <span className="ingest-suggest__neighbours">
                {t('addFromLink.suggestNeighbours', {
                  titles: neighbours.map((n) => n.title).join(', '),
                })}
              </span>
            )}
          </span>
          <button
            type="button"
            className={`ingest-suggest__accept${folderAccepted ? ' ingest-suggest__accept--on' : ''}`}
            aria-pressed={folderAccepted}
            onClick={() => setFolderAccepted((v) => !v)}
          >
            {folderAccepted ? <Check size={13} /> : null}
            {t(folderAccepted ? 'addFromLink.suggestFolderAccepted' : 'addFromLink.suggestFolderAccept')}
          </button>
        </div>
      )}

      {tags.length > 0 && (
        <div className="ingest-suggest__tags">
          <span className="ingest-suggest__label"><Tag size={12} /> {t('addFromLink.suggestTags')}</span>
          {/* #255: model-proposed tags carry the same discreet provenance
              mark as generated cards (model/date/id when known), right
              where the tags are shown — including when no card was
              generated, where previously no mark appeared at all.
              Backend vocabulary tags alone get no AI mark. */}
          {tags.some((s) => s.reason === 'ai') && (
            <AiOutputMark provenance={aiProvenance} />
          )}
          <div className="ingest-suggest__chips">
            {tags.map((s) => (
              <button
                key={s.tag}
                type="button"
                className={`ingest-suggest__chip${acceptedTags.has(s.tag) ? ' ingest-suggest__chip--on' : ''}`}
                aria-pressed={acceptedTags.has(s.tag)}
                title={t(`addFromLink.suggestTagReason.${s.reason}`, { defaultValue: s.reason })}
                onClick={() => toggleTag(s.tag)}
              >
                {acceptedTags.has(s.tag) ? <Check size={12} /> : <X size={12} />}
                {s.tag}{s.reason === 'ai' ? ` · ${t('ai.suggestedByAi')}` : ''}
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="ingest-suggest__cards">
        <span className="ingest-suggest__label">
          {t('addFromLink.suggestCards', { kept: keptCards.size, total: cards.length })}
        </span>
        {cards.length > 0 && <AiOutputMark provenance={aiProvenance} />}
        {cardsState === 'loading' && (
          <p className="ingest-suggest__state">
            <Loader2 size={13} className="ingest-suggest__spin" /> {t('addFromLink.suggestCardsLoading')}
          </p>
        )}
        {cardsState === 'unavailable' && (
          <p className="ingest-suggest__state">{t('addFromLink.suggestCardsUnavailable')}</p>
        )}
        {cards.length > 0 && (
          <>
            <ul className="ingest-suggest__card-list">
              {cards.map((card, index) => (
                <li
                  key={index}
                  className={`ingest-suggest__card${keptCards.has(index) ? '' : ' ingest-suggest__card--discarded'}`}
                >
                  <span className="ingest-suggest__card-text">
                    <strong>{card.question}</strong>
                    <span>{card.answer}</span>
                  </span>
                  <button
                    type="button"
                    className="ingest-suggest__keep"
                    aria-pressed={keptCards.has(index)}
                    onClick={() => toggleCard(index)}
                  >
                    {t(keptCards.has(index) ? 'addFromLink.suggestDiscard' : 'addFromLink.suggestKeep')}
                  </button>
                </li>
              ))}
            </ul>
            <div className="ingest-suggest__card-actions">
              <button type="button" onClick={() => setKeptCards(new Set(cards.map((_, i) => i)))}>
                {t('addFromLink.suggestKeepAll')}
              </button>
              <button type="button" onClick={() => setKeptCards(new Set())}>
                {t('addFromLink.suggestDiscardAll')}
              </button>
            </div>
          </>
        )}
      </div>

      {nothingYet && <p className="ingest-suggest__state">{t('addFromLink.suggestNone')}</p>}
    </section>
  );
}

function mergeTags(first: TagSuggestion[], second: TagSuggestion[]): TagSuggestion[] {
  const seen = new Map<string, TagSuggestion>();
  for (const suggestion of [...first, ...second]) {
    const key = suggestion.tag.trim().toLowerCase();
    if (key && !seen.has(key)) seen.set(key, { tag: key, reason: suggestion.reason });
  }
  return [...seen.values()].slice(0, 8);
}
