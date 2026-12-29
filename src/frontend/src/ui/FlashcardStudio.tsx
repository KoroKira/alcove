import OralExam from './OralExam';
import { useState, useEffect, useCallback, useRef } from 'react';
import {
  X, BookOpen, Layers, RotateCcw, ChevronRight, Check, Zap, AlertCircle, Meh, Trash2,
  Highlighter, Tags as TagsIcon, Shuffle, ListChecks, PencilLine,
} from 'lucide-react';
import type { Tab } from '../hooks/usePadTabs';
import { FSRSCard, Rating, review, today, newCard, migrateFromSM2 } from '../lib/fsrs';
import { logReview } from '../lib/reviewActivity';
import {
  fetchQueue, fetchQueueCounts, saveCards, gradeCard, deleteCard as deleteReviewCard, legacyFsrsState,
  markCardReviewed, generateQuiz,
  type ReviewCard, type CardToSave, type DraftQuestion, type QuizFormat, type FormatData,
  type QcmFormatData, type MatchingFormatData,
} from '../lib/reviewApi';
import { searchHighlights, type Highlight } from '../lib/highlights';
import { listTags, type TagInfo } from '../lib/tagControl';
import { newAiProvenance, type AiProvenance } from '../lib/chatTypes';
import { AiOutputMark } from './AiTransparency';
import { useConfirm, useToast } from './primitives';
import './FlashcardStudio.scss';
import { pressable } from '../lib/a11y';
import { api } from '../api/client';
import { useTranslation } from 'react-i18next';

interface Card {
  q: string; a: string; padId?: string; padName?: string; serverId?: string;
  /** AI marking (#255): origin + provenance + human-review trace. */
  origin?: string;
  /** Quiz format (#496): "open" (default) renders as plain Q/A;
   *  qcm/cloze/matching render their structured formatData instead. */
  format?: QuizFormat;
  formatData?: FormatData;
  sourceExcerpt?: string | null;
  aiProvenance?: AiProvenance;
  reviewedByName?: string | null;
  reviewedAt?: string | null;
}

function serverCardToCard(c: ReviewCard): { card: Card; fsrs: FSRSCard } {
  return {
    card: {
      q: c.question, a: c.answer, serverId: c.id,
      ...(c.pad_id ? { padId: c.pad_id } : {}),
      ...(c.pad_title ? { padName: c.pad_title } : {}),
      ...(c.format ? { format: c.format } : {}),
      ...(c.format_data ? { formatData: c.format_data } : {}),
      sourceExcerpt: c.source_excerpt,
      origin: c.origin,
      ...(c.origin === 'generated' || c.origin === 'quiz'
        ? {
            aiProvenance: {
              ...(c.ai_model ? { model: c.ai_model, provider: 'Ollama' } : {}),
              ...(c.ai_generated_at ? { generatedAt: c.ai_generated_at } : {}),
              ...(c.ai_generation_id ? { generationId: c.ai_generation_id } : {}),
            },
          }
        : {}),
      reviewedByName: c.reviewed_by_name,
      reviewedAt: c.reviewed_at,
    },
    fsrs: {
      due: c.due_day, stability: c.stability, difficulty: c.difficulty,
      reps: c.reps, lapses: c.lapses, state: c.state, lastReview: c.last_review_day,
    },
  };
}
interface Deck { padId: string; padName: string; cards: Card[]; }

// New key — the payload shape changed from SM-2 to FSRS. The old key
// `alcove-quiz-sm2` is read once during migration below then left alone (users
// can always clear it manually; keeping it makes rollback trivial).
const FSRS_KEY = 'alcove-quiz-fsrs';
const LEGACY_SM2_KEY = 'alcove-quiz-sm2';

function cardKey(c: Card, idx: number): string {
  return `${c.padId}-${idx}-${c.q.slice(0, 16)}`;
}

function loadFSRS(cards: Card[]): FSRSCard[] {
  let saved: Record<string, FSRSCard> = {};
  try {
    const raw = localStorage.getItem(FSRS_KEY);
    saved = raw ? JSON.parse(raw) : {};
  } catch { /* empty */ }

  // One-time migration from the old SM-2 payload — read the legacy key on the
  // first FSRS load and fill in any missing keys. We don't delete the old
  // record so rolling back stays possible.
  let legacy: Record<string, { n: number; ef: number; interval: number; due: number }> = {};
  try {
    const raw = localStorage.getItem(LEGACY_SM2_KEY);
    legacy = raw ? JSON.parse(raw) : {};
  } catch { /* empty */ }

  return cards.map((c, i) => {
    const k = cardKey(c, i);
    if (saved[k]) return saved[k];
    if (legacy[k]) return migrateFromSM2(legacy[k]);
    return newCard();
  });
}

function saveFSRS(cards: Card[], state: FSRSCard[]) {
  let saved: Record<string, FSRSCard> = {};
  try {
    const raw = localStorage.getItem(FSRS_KEY);
    saved = raw ? JSON.parse(raw) : {};
  } catch { /* empty */ }
  cards.forEach((c, i) => { const s = state[i]; if (s) saved[cardKey(c, i)] = s; });
  localStorage.setItem(FSRS_KEY, JSON.stringify(saved));
}

function parseFlashcards(raw: string, padId = 'generated', padName = 'IA'): Card[] {
  const cleaned = raw.replace(/```(?:json)?/gi, '').replace(/```/g, '').trim();
  // Accept JSON too: smaller local models often obey the content but choose a
  // safer structured representation despite the requested Q:/A: format.
  try {
    const start = cleaned.indexOf('['), end = cleaned.lastIndexOf(']');
    if (start >= 0 && end > start) {
      const items = JSON.parse(cleaned.slice(start, end + 1));
      if (Array.isArray(items)) {
        const cards = items.map(x => ({ q: String(x.q || x.question || '').trim(), a: String(x.a || x.answer || '').trim(), padId, padName }))
          .filter(x => x.q && x.a);
        if (cards.length) return cards;
      }
    }
  } catch { /* fall through to tolerant Q/A parser */ }

  const pairs: Card[] = [];
  const block = /^\s*(?:[-*]\s*)?Q\s*:\s*(.+?)\r?\n\s*(?:[-*]\s*)?A\s*:\s*([\s\S]*?)(?=\r?\n\s*(?:[-*]\s*)?Q\s*:|$)/gim;
  for (const match of cleaned.matchAll(block)) {
    const q = (match[1] ?? '').trim();
    const a = (match[2] ?? '').trim().replace(/\n{3,}/g, '\n\n');
    if (q && a) pairs.push({ q, a, padId, padName });
  }
  return pairs;
}

interface Props {
  tabs: Tab[];
  onClose: () => void;
  onSelectPad: (id: string) => void;
}

/** Format-aware preview (#496): the options a QCM offers (correct one
 *  marked, for the validator -- not a quiz-taking UI) or the pairs a
 *  matching card holds. Cloze/open need nothing extra: the blanked
 *  question and its answer already carry the whole card. */
function FormatPreview({ card }: { card: Card }) {
  const format = card.format ?? 'open';
  if (format === 'qcm' && card.formatData && 'options' in card.formatData) {
    const data = card.formatData as QcmFormatData;
    return (
      <ul className="fc-studio__format-options">
        {data.options.map((opt, i) => (
          <li key={i} className={i === data.correct_index ? 'fc-studio__format-option--correct' : ''}>
            {opt}
          </li>
        ))}
      </ul>
    );
  }
  if (format === 'matching' && card.formatData && 'pairs' in card.formatData) {
    const data = card.formatData as MatchingFormatData;
    return (
      <ul className="fc-studio__format-pairs">
        {data.pairs.map((pair, i) => (
          <li key={i}><strong>{pair.term}</strong> <Shuffle size={10} aria-hidden /> {pair.definition}</li>
        ))}
      </ul>
    );
  }
  return null;
}

export default function FlashcardStudio({ tabs, onClose, onSelectPad }: Props) {
  const { t, i18n } = useTranslation();
  const confirm = useConfirm();
  const { toast } = useToast();
  const docTabs = tabs.filter(t => t.padType === 'document' && !t.isScratch);

  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [cards, setCards] = useState<Card[]>([]);
  const [srsState, setSrsState] = useState<FSRSCard[]>([]);
  const [dueOnly, setDueOnly] = useState(false);
  const [queue, setQueue] = useState<number[]>([]);
  const [queueIdx, setQueueIdx] = useState(0);
  const [flipped, setFlipped] = useState(false);
  const [score, setScore] = useState({ ok: 0, ko: 0 });
  const [done, setDone] = useState(false);
  const [status, setStatus] = useState<'idle' | 'loading' | 'generating'>('idle');
  const [error, setError] = useState('');
  const [topic, setTopic] = useState('');
  // Keep/discard step (#119): extracted/generated cards wait here until
  // the user confirms which ones enter the persisted queue.
  const [pending, setPending] = useState<Card[] | null>(null);
  const [pendingOrigin, setPendingOrigin] = useState<'extract' | 'generated'>('extract');
  const [pendingProvenance, setPendingProvenance] = useState<AiProvenance | undefined>(undefined);
  const [kept, setKept] = useState<Set<number>>(new Set());

  // Multi-format quiz generation (#496): source picker (highlights/tags,
  // on top of the pad selection above) + deterministic draft review.
  const [quizSourceOpen, setQuizSourceOpen] = useState<'highlights' | 'tags' | null>(null);
  const [highlightQuery, setHighlightQuery] = useState('');
  const [highlightResults, setHighlightResults] = useState<Highlight[]>([]);
  const [selectedHighlightIds, setSelectedHighlightIds] = useState<Set<string>>(new Set());
  const [tagList, setTagList] = useState<TagInfo[]>([]);
  const [selectedTags, setSelectedTags] = useState<Set<string>>(new Set());
  const [quizFormats, setQuizFormats] = useState<Set<QuizFormat>>(
    new Set(['open', 'qcm', 'cloze', 'matching']),
  );
  const [quizGenerating, setQuizGenerating] = useState(false);
  const [oral, setOral] = useState(false);
  const [queueInfo, setQueueInfo] = useState<{ total: number; due: number } | null>(null);
  const [saving, setSaving] = useState(false);
  // One-step undo for card deletion (same pattern as DatabasePad): the
  // snapshot lives 12 s, undo re-saves the card server-side with its
  // FSRS state when it had one.
  const [deletedCard, setDeletedCard] = useState<{
    card: Card; fsrs: FSRSCard | undefined; cardIdx: number; queuePos: number;
  } | null>(null);
  const [deleting, setDeleting] = useState(false);
  const undoTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const cardRef = useRef<HTMLDivElement | null>(null);
  const clearDeletedCard = useCallback(() => {
    if (undoTimer.current) clearTimeout(undoTimer.current);
    undoTimer.current = null;
    setDeletedCard(null);
  }, []);
  useEffect(() => () => {
    if (undoTimer.current) clearTimeout(undoTimer.current);
  }, []);

  const togglePad = (id: string) => setSelectedIds(prev => {
    const next = new Set(prev);
    next.has(id) ? next.delete(id) : next.add(id);
    return next;
  });

  const toggleHighlight = (id: string) => setSelectedHighlightIds(prev => {
    const next = new Set(prev);
    next.has(id) ? next.delete(id) : next.add(id);
    return next;
  });

  const toggleTag = (tag: string) => setSelectedTags(prev => {
    const next = new Set(prev);
    next.has(tag) ? next.delete(tag) : next.add(tag);
    return next;
  });

  const toggleFormat = (format: QuizFormat) => setQuizFormats(prev => {
    const next = new Set(prev);
    if (next.has(format)) { if (next.size > 1) next.delete(format); } else next.add(format);
    return next;
  });

  // Highlights are searched (not just listed) since the library can hold
  // many; tags are a small bounded list (#491's own cap). Both load lazily
  // -- only once their picker is actually opened.
  useEffect(() => {
    if (quizSourceOpen !== 'highlights') return;
    let cancelled = false;
    const timer = setTimeout(() => {
      searchHighlights(highlightQuery.trim(), 0)
        .then(data => { if (!cancelled) setHighlightResults(data.items); })
        .catch(() => { if (!cancelled) setHighlightResults([]); });
    }, highlightQuery ? 250 : 0);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [quizSourceOpen, highlightQuery]);

  useEffect(() => {
    if (quizSourceOpen !== 'tags' || tagList.length > 0) return;
    let cancelled = false;
    listTags(100).then(data => { if (!cancelled) setTagList(data.tags); }).catch(() => { /* picker stays empty */ });
    return () => { cancelled = true; };
  }, [quizSourceOpen, tagList.length]);

  const generateMultiQuiz = async () => {
    if (quizGenerating || !quizFormats.size) return;
    if (!selectedHighlightIds.size && !selectedTags.size && !selectedIds.size) return;
    setQuizGenerating(true); setError('');
    try {
      const data = await generateQuiz({
        pad_ids: [...selectedIds],
        highlight_ids: [...selectedHighlightIds],
        tags: [...selectedTags],
        formats: [...quizFormats],
        max_questions: 12,
        lang: i18n.language.startsWith('fr') ? 'fr' : i18n.language.startsWith('es') ? 'es' : 'en',
      });
      if (!data.questions.length) {
        setError(t('flashcardStudio.quizNoQuestions'));
        setQuizGenerating(false);
        return;
      }
      const draftCards: Card[] = data.questions.map((d: DraftQuestion) => ({
        q: d.question, a: d.answer,
        ...(d.pad_id ? { padId: d.pad_id } : {}),
        ...(d.pad_title ? { padName: d.pad_title } : {}),
        format: d.format,
        formatData: d.format_data,
        sourceExcerpt: d.source_excerpt,
      }));
      setPendingOrigin('generated');
      setPendingProvenance(undefined);
      setPending(draftCards);
      setKept(new Set(draftCards.map((_, i) => i)));
    } catch {
      setError(t('flashcardStudio.connectionError'));
    }
    setQuizGenerating(false);
  };

  const startServerSession = useCallback((serverCards: ReviewCard[]) => {
    const mapped = serverCards.map(serverCardToCard);
    const now = today();
    const q = mapped
      .map((_, i) => i)
      .filter(i => !dueOnly || (mapped[i]?.fsrs.due ?? 0) <= now)
      .sort((a, b) => (mapped[a]?.fsrs.due ?? 0) - (mapped[b]?.fsrs.due ?? 0));
    setCards(mapped.map(m => m.card));
    setSrsState(mapped.map(m => m.fsrs));
    setQueue(q);
    setQueueIdx(0);
    setFlipped(false);
    setScore({ ok: 0, ko: 0 });
    setDone(q.length === 0);
  }, [dueOnly]);

  // The persisted queue is the entry point: reopening the studio on any
  // device shows the same due count (#119).
  useEffect(() => {
    if (oral) return;
    let cancelled = false;
    const controller = new AbortController();
    fetchQueueCounts(controller.signal)
      .then(data => { if (!cancelled && typeof data?.total === 'number') setQueueInfo({ total: data.total, due: data.due }); })
      .catch(() => { /* offline/demo: extraction flow still works locally */ });
    // Abort on unmount so api.get's retry backoff cannot fire requests
    // after the studio is closed (they leaked into other test suites
    // sharing the worker and, in prod, hit the API for a dead view).
    return () => { cancelled = true; controller.abort(); };
  }, [oral]);

  const reviewDueQueue = async () => {
    setError('');
    try {
      const data = await fetchQueue(dueOnly);
      setQueueInfo({ total: data.total, due: data.due });
      if (!data.cards.length) { setError(t('flashcardStudio.queueEmpty')); return; }
      startServerSession(data.cards);
    } catch { setError(t('flashcardStudio.connectionError')); }
  };

  const startSession = useCallback((allCards: Card[]) => {
    const loaded = loadFSRS(allCards);
    setSrsState(loaded);
    const now = today();
    const q = allCards
      .map((_, i) => i)
      .filter(i => !dueOnly || (loaded[i]?.due ?? 0) <= now)
      .sort(() => Math.random() - 0.5);
    setCards(allCards);
    setQueue(q);
    setQueueIdx(0);
    setFlipped(false);
    setScore({ ok: 0, ko: 0 });
    setDone(q.length === 0);
  }, [dueOnly]);

  const extract = async () => {
    if (!selectedIds.size) return;
    setStatus('loading'); setError('');
    try {
      const data = await api.post<{ decks?: Deck[] }>('/api/ai/quiz/extract', {
        body: { pad_ids: [...selectedIds] },
      });
      const decks: Deck[] = data.decks ?? [];
      const all: Card[] = decks.flatMap(d => d.cards.map(c => ({ ...c, padId: d.padId, padName: d.padName })));
      if (!all.length) { setError(t('flashcardStudio.noQaFound')); setStatus('idle'); return; }
      setPendingOrigin('extract');
      setPending(all);
      setKept(new Set(all.map((_, i) => i)));
    } catch { setError(t('flashcardStudio.connectionError')); }
    setStatus('idle');
  };

  const generate = async () => {
    if (!selectedIds.size) return;
    setStatus('generating'); setError('');
    try {
      const { quizGenerate } = await import('../lib/aiPrompts');
      const { resolveAvailableChatModel } = await import('../hooks/useOllama');
      const model = await resolveAvailableChatModel(localStorage.getItem('pad-ws-ai-model') || undefined);
      localStorage.setItem('pad-ws-ai-model', model);
      const raw = await quizGenerate(model, [...selectedIds], topic || undefined, 8, i18n.language.startsWith('fr') ? 'fr' : 'en');
      const all = parseFlashcards(raw, 'generated', t('ai.assistant'));
      if (!all.length) { setError(t('flashcardStudio.aiNoCards')); setStatus('idle'); return; }
      setPendingProvenance(newAiProvenance(model));
      setPendingOrigin('generated');
      setPending(all);
      setKept(new Set(all.map((_, i) => i)));
    } catch (e) {
      setError(t('flashcardStudio.generateFailed', { message: e instanceof Error ? e.message : t('flashcardStudio.ollamaUnavailable') }));
    }
    setStatus('idle');
  };

  const confirmPending = async () => {
    if (!pending || !kept.size || saving) return;
    const chosen = pending
      .map((card, index) => ({ card, index }))
      .filter(({ index }) => kept.has(index));
    setSaving(true); setError('');
    try {
      const payload: CardToSave[] = chosen.map(({ card, index }) => {
        const item: CardToSave = {
          question: card.q,
          answer: card.a,
          // 'generated' is a synthetic pad id, not a real pad.
          pad_id: card.padId && card.padId !== 'generated' ? card.padId : null,
          pad_title: card.padName ?? null,
          origin: pendingOrigin,
          ...(card.sourceExcerpt ? { source_excerpt: card.sourceExcerpt } : {}),
          ...(card.format && card.format !== 'open' ? { format: card.format, format_data: card.formatData } : {}),
          ...(pendingOrigin === 'generated' && pendingProvenance
            ? {
                ai_provenance: {
                  ...(pendingProvenance.model ? { model: pendingProvenance.model } : {}),
                  ...(pendingProvenance.generatedAt ? { generated_at: pendingProvenance.generatedAt } : {}),
                  ...(pendingProvenance.generationId ? { generation_id: pendingProvenance.generationId } : {}),
                },
              }
            : {}),
        };
        const legacy = legacyFsrsState(card.padId, index, card.q);
        if (legacy) item.fsrs = legacy;
        return item;
      });
      const data = await saveCards(payload);
      setPending(null);
      setQueueInfo(prev => prev
        ? { total: prev.total + data.created, due: prev.due + data.created }
        : prev);
      startServerSession(data.cards);
    } catch {
      // Server unreachable or read-only demo: keep the old local-only
      // session rather than losing the extracted cards, and say so.
      setError(t('flashcardStudio.saveFailedLocal'));
      setPending(null);
      startSession(chosen.map(({ card }) => card));
    }
    setSaving(false);
  };

  const toggleKept = (index: number) => setKept(prev => {
    const next = new Set(prev);
    next.has(index) ? next.delete(index) : next.add(index);
    return next;
  });

  const currentCardIdx = queue[queueIdx] ?? -1;
  const currentCard = currentCardIdx >= 0 ? cards[currentCardIdx] : null;

  const answer = (rating: Rating) => {
    if (currentCardIdx < 0 || !flipped) return;
    const currentSrs = srsState[currentCardIdx];
    if (!currentSrs) return;
    const updatedCard = review(currentSrs, rating);
    const nextState = [...srsState];
    nextState[currentCardIdx] = updatedCard;
    setSrsState(nextState);
    saveFSRS(cards, nextState);
    // Persist server-side when this card lives in the queue; the local
    // FSRS computation above is optimistic, the server reply wins.
    const serverId = cards[currentCardIdx]?.serverId;
    if (serverId) {
      gradeCard(serverId, rating)
        .then(saved => {
          setSrsState(prev => {
            const next = [...prev];
            next[currentCardIdx] = serverCardToCard(saved).fsrs;
            return next;
          });
        })
        .catch(() => setError(t('flashcardStudio.gradeSaveFailed')));
    }
    // "Again" counts as ko, everything else as ok (Hard still means recalled).
    logReview(rating >= 2);
    setScore(s => ({
      ...s,
      ok: rating >= 2 ? s.ok + 1 : s.ok,
      ko: rating === 1 ? s.ko + 1 : s.ko,
    }));
    const nextIdx = queueIdx + 1;
    if (nextIdx >= queue.length) { setDone(true); return; }
    setQueueIdx(nextIdx);
    setFlipped(false);
  };

  // Keyboard review loop (#33): Space/Enter reveals, 1-4 grades
  // (Again/Hard/Good/Easy), so a whole session runs without the mouse.
  // Digits match the physical key (Digit1..Digit4 / numpad) so AZERTY
  // works unshifted, where the digit row types other characters.
  // Typing fields keep their keys, and a focused control keeps its
  // native Space/Enter activation (the card itself via pressable()).
  useEffect(() => {
    if (oral || !currentCard || done || pending) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target instanceof HTMLElement ? e.target : null;
      if (target?.closest('input, textarea, select, [contenteditable="true"]')) return;
      if (!flipped) {
        if (e.key !== ' ' && e.key !== 'Enter') return;
        if (target?.closest('button, a, [role="button"]')) return;
        e.preventDefault();
        setFlipped(true);
        return;
      }
      if (e.key === ' ' && !target?.closest('button, a, [role="button"]')) {
        e.preventDefault(); // revealed: Space must not scroll the panel
        return;
      }
      if (e.repeat) return;
      const digit = /^(?:Digit|Numpad)([1-4])$/.exec(e.code)?.[1]
        ?? (/^[1-4]$/.test(e.key) ? e.key : null);
      if (!digit) return;
      e.preventDefault();
      answer(Number(digit) as Rating);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
    // answer() reads queueIdx/cards/srsState: rebind when they change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [oral, currentCard, done, pending, flipped, queueIdx, cards, srsState]);

  // Land focus on the card when a session starts and on each next card,
  // so Space/Enter/1-4 work immediately without hunting for the card.
  useEffect(() => {
    if (oral || !currentCard || done || pending) return;
    cardRef.current?.focus({ preventScroll: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queueIdx, done, pending, cards.length]);

  // Traceable human review (#255): server stamps who/when.
  const toggleCardReviewed = async (card: Card) => {
    if (!card.serverId) return;
    try {
      const saved = await markCardReviewed(card.serverId, !card.reviewedAt);
      setCards(prev => prev.map(c => (c.serverId === saved.id
        ? { ...c, reviewedByName: saved.reviewed_by_name, reviewedAt: saved.reviewed_at }
        : c)));
    } catch {
      toast({ message: t('ai.reviewMarkFailed'), tone: 'error' });
    }
  };

  const deleteCurrentCard = async () => {
    if (!currentCard || deleting) return;
    const cardIdx = currentCardIdx;
    const queuePos = queueIdx;
    const card = currentCard;
    const fsrs = srsState[cardIdx];
    const confirmed = await confirm({
      title: t('flashcardStudio.deleteCardTitle'),
      message: t('flashcardStudio.deleteCardMessage', {
        question: card.q.length > 90 ? `${card.q.slice(0, 90)}…` : card.q,
      }),
      confirmLabel: t('flashcardStudio.deleteCard'),
      danger: true,
    });
    if (!confirmed) return;
    setDeleting(true);
    try {
      // Server first: on failure the card stays put and no success is shown.
      if (card.serverId) await deleteReviewCard(card.serverId);
    } catch {
      toast({ message: t('flashcardStudio.cardDeleteFailed'), tone: 'error' });
      setDeleting(false);
      return;
    }
    setCards(prev => prev.filter((_, i) => i !== cardIdx));
    setSrsState(prev => prev.filter((_, i) => i !== cardIdx));
    const nextQueue = queue.filter(i => i !== cardIdx).map(i => (i > cardIdx ? i - 1 : i));
    setQueue(nextQueue);
    setFlipped(false);
    if (queuePos >= nextQueue.length) setDone(true);
    else setQueueIdx(queuePos);
    if (card.serverId) {
      setQueueInfo(prev => prev
        ? {
            total: Math.max(0, prev.total - 1),
            due: Math.max(0, prev.due - ((fsrs?.due ?? Infinity) <= today() ? 1 : 0)),
          }
        : prev);
    }
    if (undoTimer.current) clearTimeout(undoTimer.current);
    setDeletedCard({ card, fsrs, cardIdx, queuePos });
    undoTimer.current = setTimeout(() => setDeletedCard(null), 12000);
    toast({ message: t('flashcardStudio.cardDeleted'), tone: 'success' });
    setDeleting(false);
  };

  const undoDeleteCard = async () => {
    if (!deletedCard || deleting) return;
    const { card, fsrs, cardIdx, queuePos } = deletedCard;
    let restored = card;
    if (card.serverId) {
      setDeleting(true);
      try {
        const data = await saveCards([{
          question: card.q,
          answer: card.a,
          pad_id: card.padId && card.padId !== 'generated' ? card.padId : null,
          pad_title: card.padName ?? null,
          origin: 'manual',
          ...(fsrs
            ? {
                fsrs: {
                  due_day: fsrs.due, stability: fsrs.stability,
                  difficulty: fsrs.difficulty, reps: fsrs.reps,
                  lapses: fsrs.lapses, state: fsrs.state,
                  last_review_day: fsrs.lastReview,
                },
              }
            : {}),
        }]);
        const saved = data.cards[0];
        if (saved) restored = { ...card, serverId: saved.id };
        setQueueInfo(prev => prev
          ? {
              total: prev.total + data.created,
              due: prev.due + ((fsrs?.due ?? Infinity) <= today() ? data.created : 0),
            }
          : prev);
      } catch {
        // Keep the undo banner so the user can retry.
        toast({ message: t('flashcardStudio.cardUndoFailed'), tone: 'error' });
        setDeleting(false);
        return;
      }
      setDeleting(false);
    }
    setCards(prev => {
      const next = [...prev];
      next.splice(Math.min(cardIdx, next.length), 0, restored);
      return next;
    });
    setSrsState(prev => {
      const next = [...prev];
      next.splice(Math.min(cardIdx, next.length), 0, fsrs ?? newCard());
      return next;
    });
    setQueue(prev => {
      const shifted = prev.map(i => (i >= cardIdx ? i + 1 : i));
      shifted.splice(Math.min(queuePos, shifted.length), 0, cardIdx);
      return shifted;
    });
    setQueueIdx(queuePos);
    setDone(false);
    setFlipped(false);
    clearDeletedCard();
  };

  const nowDay = today();
  const dueCount = srsState.filter(c => c.due <= nowDay).length;
  const progress = queue.length ? Math.round((queueIdx / queue.length) * 100) : 0;

  return (
    <div className="fc-studio" onClick={e => e.target === e.currentTarget && onClose()}>
      <div className="fc-studio__panel">

        {/* Header */}
        <div className="fc-studio__header">
          <span className="fc-studio__title"><BookOpen size={16} /> {t('sidebar.flashcards')}</span>
          <button className="fc-studio__close" onClick={onClose} aria-label={t('flashcardStudio.close')}><X size={16} /></button>
        </div>

        {oral ? (
          <OralExam onExit={() => setOral(false)} onSource={id => { onSelectPad(id); onClose(); }} />
        ) : <div className="fc-studio__body">

          {/* LEFT — source selector */}
          <aside className="fc-studio__aside">
            {!pending && !quizGenerating && !currentCard && status === 'idle' && (
              <button className="oral-start" onClick={() => setOral(true)}>{t('oral507.start')}</button>
            )}
            {queueInfo && queueInfo.total > 0 && (
              <div className="fc-studio__queue-box">
                <p className="fc-studio__aside-label">{t('flashcardStudio.queueTitle')}</p>
                <p className="fc-studio__queue-count">
                  {t('flashcardStudio.queueDue', { due: queueInfo.due, total: queueInfo.total })}
                </p>
                <button className="fc-studio__btn fc-studio__btn--extract" onClick={reviewDueQueue}>
                  <BookOpen size={13} /> {t('flashcardStudio.reviewQueue')}
                </button>
              </div>
            )}
            <p className="fc-studio__aside-label">{t('flashcardStudio.sourceDocuments')}</p>
            <div className="fc-studio__doc-list">
              {docTabs.length === 0 && <p className="fc-studio__no-docs">{t('flashcardStudio.noDocuments')}</p>}
              {docTabs.map(tab => (
                <label key={tab.id} className={`fc-studio__doc-item${selectedIds.has(tab.id) ? ' fc-studio__doc-item--checked' : ''}`}>
                  <input type="checkbox" checked={selectedIds.has(tab.id)} onChange={() => togglePad(tab.id)} />
                  <span>{tab.title}</span>
                </label>
              ))}
            </div>

            <div className="fc-studio__topic">
              <input
                className="fc-studio__topic-input"
                placeholder={t('flashcardStudio.topicPlaceholder')}
                value={topic}
                onChange={e => setTopic(e.target.value)}
              />
            </div>

            <div className="fc-studio__actions">
              <button
                className="fc-studio__btn fc-studio__btn--extract"
                onClick={extract}
                disabled={!selectedIds.size || status !== 'idle'}
              >
                <BookOpen size={13} />
                {status === 'loading' ? t('flashcardStudio.extracting') : t('flashcardStudio.extractQa')}
              </button>
              <button
                className="fc-studio__btn fc-studio__btn--ai"
                onClick={generate}
                disabled={!selectedIds.size || status !== 'idle'}
              >
                <Layers size={13} />
                {status === 'generating' ? t('flashcardStudio.generating') : t('flashcardStudio.generateAi')}
              </button>
            </div>

            {/* Multi-format quiz (#496): highlights/tags on top of the pad
                selection above, 4 deterministic formats, drafts reviewed
                one by one before any of them can reach FSRS. */}
            <div className="fc-studio__quiz-source">
              <p className="fc-studio__aside-label">{t('flashcardStudio.quizSourceTitle')}</p>
              <div className="fc-studio__quiz-source-tabs">
                <button
                  type="button"
                  className={`fc-studio__quiz-source-tab${quizSourceOpen === 'highlights' ? ' fc-studio__quiz-source-tab--active' : ''}`}
                  onClick={() => setQuizSourceOpen(v => (v === 'highlights' ? null : 'highlights'))}
                >
                  <Highlighter size={12} /> {t('flashcardStudio.quizSourceHighlights')}
                  {selectedHighlightIds.size > 0 && ` (${selectedHighlightIds.size})`}
                </button>
                <button
                  type="button"
                  className={`fc-studio__quiz-source-tab${quizSourceOpen === 'tags' ? ' fc-studio__quiz-source-tab--active' : ''}`}
                  onClick={() => setQuizSourceOpen(v => (v === 'tags' ? null : 'tags'))}
                >
                  <TagsIcon size={12} /> {t('flashcardStudio.quizSourceTags')}
                  {selectedTags.size > 0 && ` (${selectedTags.size})`}
                </button>
              </div>

              {quizSourceOpen === 'highlights' && (
                <div className="fc-studio__quiz-picker">
                  <input
                    type="search"
                    className="fc-studio__topic-input"
                    placeholder={t('highlights.search')}
                    value={highlightQuery}
                    onChange={e => setHighlightQuery(e.target.value)}
                    aria-label={t('highlights.search')}
                  />
                  {highlightResults.length === 0 && (
                    <p className="fc-studio__quiz-picker-empty">{t('highlights.empty')}</p>
                  )}
                  <ul className="fc-studio__quiz-picker-list">
                    {highlightResults.map(h => (
                      <li key={h.id}>
                        <label>
                          <input
                            type="checkbox"
                            checked={selectedHighlightIds.has(h.id)}
                            onChange={() => toggleHighlight(h.id)}
                          />
                          <span className="fc-studio__quiz-picker-quote">“{h.quote}”</span>
                          <em>{h.title}</em>
                        </label>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {quizSourceOpen === 'tags' && (
                <div className="fc-studio__quiz-picker">
                  {tagList.length === 0 && (
                    <p className="fc-studio__quiz-picker-empty">{t('flashcardStudio.quizNoTags')}</p>
                  )}
                  <ul className="fc-studio__quiz-picker-list fc-studio__quiz-picker-list--chips">
                    {tagList.map(tag => (
                      <li key={tag.tag}>
                        <label className={selectedTags.has(tag.tag) ? 'fc-studio__tag-chip--checked' : ''}>
                          <input
                            type="checkbox"
                            checked={selectedTags.has(tag.tag)}
                            onChange={() => toggleTag(tag.tag)}
                          />
                          <span>#{tag.tag} ({tag.count})</span>
                        </label>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="fc-studio__quiz-formats">
                {(['open', 'qcm', 'cloze', 'matching'] as QuizFormat[]).map(format => (
                  <label key={format} className={quizFormats.has(format) ? 'fc-studio__format-chip--checked' : ''}>
                    <input type="checkbox" checked={quizFormats.has(format)} onChange={() => toggleFormat(format)} />
                    {t(`flashcardStudio.format.${format}`)}
                  </label>
                ))}
              </div>

              <button
                type="button"
                className="fc-studio__btn fc-studio__btn--ai"
                onClick={generateMultiQuiz}
                disabled={
                  quizGenerating
                  || (!selectedHighlightIds.size && !selectedTags.size && !selectedIds.size)
                }
              >
                <ListChecks size={13} />
                {quizGenerating ? t('flashcardStudio.quizGenerating') : t('flashcardStudio.quizGenerate')}
              </button>
            </div>

            {error && (
              <div className="fc-studio__error"><AlertCircle size={12} /> {error}</div>
            )}

            {cards.length > 0 && (
              <div className="fc-studio__meta">
                <span>{t('flashcardStudio.cardsCount', { count: cards.length })}</span>
                {dueCount > 0 && <span className="fc-studio__due">{t('flashcardStudio.dueCount', { count: dueCount })}</span>}
                <label className="fc-studio__due-toggle">
                  <input type="checkbox" checked={dueOnly} onChange={e => setDueOnly(e.target.checked)} />
                  {t('flashcardStudio.dueOnly')}
                </label>
              </div>
            )}
          </aside>

          {/* CENTER — card + controls */}
          <main className="fc-studio__main">
            {deletedCard && (
              <div role="status" className="fc-studio__undo-banner">
                <span>{t('flashcardStudio.cardDeleted')}</span>
                <button
                  className="fc-studio__btn fc-studio__btn--ghost"
                  onClick={undoDeleteCard}
                  disabled={deleting}
                >
                  {t('flashcardStudio.undoDelete')}
                </button>
                <button
                  className="fc-studio__close"
                  onClick={clearDeletedCard}
                  aria-label={t('common.close')}
                >
                  <X size={12} />
                </button>
              </div>
            )}
            {pending && (
              <div className="fc-studio__pending">
                <div className="fc-studio__pending-head">
                  <h2>{t('flashcardStudio.keepTitle')}</h2>
                  <p>{t('flashcardStudio.keepSub', { count: kept.size, total: pending.length })}</p>
                  {pendingOrigin === 'generated' && <AiOutputMark provenance={pendingProvenance} />}
                </div>
                <ul className="fc-studio__pending-list">
                  {pending.map((card, index) => (
                    <li key={index} className={`fc-studio__pending-item${kept.has(index) ? '' : ' fc-studio__pending-item--discarded'}`}>
                      <label>
                        <input
                          type="checkbox"
                          checked={kept.has(index)}
                          onChange={() => toggleKept(index)}
                          aria-label={card.q}
                        />
                        <span className="fc-studio__pending-text">
                          {card.format && card.format !== 'open' && (
                            <span className="fc-studio__format-badge">{t(`flashcardStudio.format.${card.format}`)}</span>
                          )}
                          <strong>{card.q}</strong>
                          <span>{card.a}</span>
                          <FormatPreview card={card} />
                          {card.sourceExcerpt && <blockquote>{card.sourceExcerpt}</blockquote>}
                          {card.padId && card.padName && (
                            <button
                              type="button"
                              className="fc-studio__pending-source"
                              onClick={e => { e.preventDefault(); onSelectPad(card.padId!); }}
                            >
                              <ChevronRight size={10} /> {card.padName}
                            </button>
                          )}
                        </span>
                      </label>
                    </li>
                  ))}
                </ul>
                <div className="fc-studio__pending-actions">
                  <button
                    className="fc-studio__btn fc-studio__btn--extract"
                    onClick={confirmPending}
                    disabled={!kept.size || saving}
                  >
                    <Check size={13} />
                    {saving
                      ? t('flashcardStudio.saving')
                      : t('flashcardStudio.addToQueue', { count: kept.size })}
                  </button>
                  <button
                    className="fc-studio__btn fc-studio__btn--ghost"
                    onClick={() => setPending(null)}
                    disabled={saving}
                  >
                    {t('flashcardStudio.discardAll')}
                  </button>
                </div>
              </div>
            )}

            {!pending && !cards.length && (
              <div className="fc-studio__empty">
                <BookOpen size={22} aria-hidden="true" />
                <p>{t('flashcardStudio.emptySelect')}<br /><strong>{t('flashcardStudio.extractQa')}</strong> {t('flashcardStudio.emptyOr')} <strong>{t('flashcardStudio.generateAi')}</strong></p>
              </div>
            )}

            {!pending && cards.length > 0 && !done && currentCard && (
              <>
                {/* Progress */}
                <div className="fc-studio__progress-bar">
                  <div className="fc-studio__progress-fill" style={{ width: `${progress}%` }} />
                </div>
                <div className="fc-studio__progress-label">
                  {queueIdx + 1} / {queue.length} · ✓ {score.ok} · ✕ {score.ko}
                </div>
                {(currentCard.origin === 'generated' || currentCard.origin === 'quiz') && (
                  <div className="fc-studio__ai-mark">
                    <AiOutputMark provenance={currentCard.aiProvenance} />
                    {currentCard.reviewedAt ? (
                      <span className="fc-studio__reviewed">
                        <Check size={11} aria-hidden /> {t('ai.reviewedBy', {
                          name: currentCard.reviewedByName || t('ai.reviewedUnknown'),
                          date: new Date(currentCard.reviewedAt).toLocaleString(i18n.language, { dateStyle: 'medium', timeStyle: 'short' }),
                        })}
                      </span>
                    ) : null}
                    {currentCard.serverId && (
                      <button
                        type="button"
                        className="fc-studio__review-btn"
                        onClick={() => toggleCardReviewed(currentCard)}
                      >
                        {currentCard.reviewedAt ? t('ai.markUnreviewed') : t('ai.markReviewed')}
                      </button>
                    )}
                  </div>
                )}
                <div className="fc-studio__session-actions">
                  <button
                    className="fc-studio__delete-btn"
                    onClick={deleteCurrentCard}
                    disabled={deleting}
                  >
                    <Trash2 size={12} aria-hidden="true" /> {t('flashcardStudio.deleteCard')}
                  </button>
                </div>

                {/* Card */}
                <div
                  ref={cardRef}
                  className={`fc-studio__card${flipped ? ' fc-studio__card--flipped' : ''}`}
                  onClick={() => setFlipped(true)}
                  aria-keyshortcuts="Space Enter"
                  {...pressable(() => setFlipped(true))}
                >
                  <div className="fc-studio__card-inner">
                    <div className="fc-studio__card-front">
                      <span className="fc-studio__card-label">Q</span>
                      <p className="fc-studio__card-text">{currentCard.q}</p>
                      {currentCard.format === 'qcm' && <FormatPreview card={currentCard} />}
                      {!flipped && <span className="fc-studio__card-hint">{t('flashcardStudio.clickReveal')}</span>}
                    </div>
                    <div className="fc-studio__card-back">
                      <span className="fc-studio__card-label fc-studio__card-label--a">A</span>
                      <p className="fc-studio__card-text">{currentCard.a}</p>
                      {currentCard.format === 'matching' && <FormatPreview card={currentCard} />}
                      {currentCard.sourceExcerpt && <blockquote className="fc-studio__card-quote">{currentCard.sourceExcerpt}</blockquote>}
                      {currentCard.padName && (
                        <button
                          className="fc-studio__card-src"
                          onClick={e => { e.stopPropagation(); if (currentCard.padId) { onSelectPad(currentCard.padId); onClose(); } }}
                        >
                          <ChevronRight size={10} /> {currentCard.padName}
                        </button>
                      )}
                    </div>
                  </div>
                </div>

                {/* Answer buttons — FSRS 4-rating scale */}
                {flipped && (
                  <div className="fc-studio__btns">
                    <button className="fc-studio__ans fc-studio__ans--ko" onClick={() => answer(1)} aria-keyshortcuts="1">
                      <AlertCircle size={14} /> {t('flashcardStudio.ratingAgain')}
                      <kbd className="fc-studio__ans-key" aria-hidden="true">1</kbd>
                    </button>
                    <button className="fc-studio__ans fc-studio__ans--hard" onClick={() => answer(2)} aria-keyshortcuts="2">
                      <Meh size={14} /> {t('flashcardStudio.ratingHard')}
                      <kbd className="fc-studio__ans-key" aria-hidden="true">2</kbd>
                    </button>
                    <button className="fc-studio__ans fc-studio__ans--ok" onClick={() => answer(3)} aria-keyshortcuts="3">
                      <Check size={14} /> {t('flashcardStudio.ratingGood')}
                      <kbd className="fc-studio__ans-key" aria-hidden="true">3</kbd>
                    </button>
                    <button className="fc-studio__ans fc-studio__ans--ez" onClick={() => answer(4)} aria-keyshortcuts="4">
                      <Zap size={14} /> {t('flashcardStudio.ratingEasy')}
                      <kbd className="fc-studio__ans-key" aria-hidden="true">4</kbd>
                    </button>
                  </div>
                )}
              </>
            )}

            {!pending && cards.length > 0 && done && (
              <div className="fc-studio__done">
                <span className="fc-studio__done-icon"><Check size={20} aria-hidden="true" /></span>
                <h2>{t('flashcardStudio.sessionDone')}</h2>
                <p>{t('flashcardStudio.scoreSummary', { ok: score.ok, ko: score.ko })}</p>
                <button className="fc-studio__btn fc-studio__btn--extract" style={{ marginTop: 16 }} onClick={() => startSession(cards)}>
                  <RotateCcw size={13} /> {t('flashcardStudio.restart')}
                </button>
              </div>
            )}

            {!pending && cards.length > 0 && !done && queue.length === 0 && (
              <div className="fc-studio__done">
                <span className="fc-studio__done-icon"><Layers size={20} aria-hidden="true" /></span>
                <h2>{t('flashcardStudio.noCardsDue')}</h2>
                <p>{t('flashcardStudio.allUpToDate')}</p>
                <button className="fc-studio__btn fc-studio__btn--extract" style={{ marginTop: 16 }} onClick={() => { setDueOnly(false); startSession(cards); }}>
                  <RotateCcw size={13} /> {t('flashcardStudio.reviewAll')}
                </button>
              </div>
            )}
          </main>
        </div>}
      </div>
    </div>
  );
}
