/**
 * Client for the persisted FSRS review queue (issues #119/#120).
 *
 * The server is the source of truth now; localStorage (`alcove-quiz-fsrs`)
 * is only read once, to migrate pre-existing scheduling state onto cards
 * the first time they are saved server-side.
 */
import { api } from '../api/client';
import { FSRSCard, Rating, today } from './fsrs';

/** Fired after a successful queue mutation (cards saved/graded) so
 *  passive counters — the sidebar flashcards badge — can refresh from
 *  the server instead of trusting a local snapshot. */
export const REVIEW_QUEUE_CHANGED_EVENT = 'alcove:review-queue-changed';

function notifyQueueChanged(): void {
  try { window.dispatchEvent(new Event(REVIEW_QUEUE_CHANGED_EVENT)); } catch { /* non-browser */ }
}

/** Quiz formats (#496): "open" is the original plain question/answer
 *  card; the other three carry their structured payload in format_data. */
export type QuizFormat = 'open' | 'qcm' | 'cloze' | 'matching';

export interface QcmFormatData { options: string[]; correct_index: number }
export interface ClozeFormatData { blank: string }
export interface MatchingPair {
  term: string;
  definition: string;
  pad_id: string | null;
  pad_title: string | null;
  highlight_id: string | null;
  source_excerpt: string;
}
export interface MatchingFormatData { pairs: MatchingPair[] }
export type FormatData = QcmFormatData | ClozeFormatData | MatchingFormatData | null;

export interface ReviewCard {
  id: string;
  pad_id: string | null;
  pad_title: string | null;
  question: string;
  answer: string;
  source_excerpt: string | null;
  source_timestamp_seconds: number | null;
  origin: string;
  format: QuizFormat;
  format_data: FormatData;
  /** AI provenance (#255); null = not recorded / not AI-generated. */
  ai_model: string | null;
  ai_generated_at: string | null;
  ai_generation_id: string | null;
  /** Traceable human review (#255); null = not reviewed yet. */
  reviewed_by_id: string | null;
  reviewed_by_name: string | null;
  reviewed_at: string | null;
  due_day: number;
  stability: number;
  difficulty: number;
  reps: number;
  lapses: number;
  state: FSRSCard['state'];
  last_review_day: number;
}

export interface CardToSave {
  question: string;
  answer: string;
  pad_id?: string | null;
  pad_title?: string | null;
  source_excerpt?: string | null;
  origin: 'extract' | 'generated' | 'quiz' | 'manual';
  format?: QuizFormat;
  format_data?: FormatData;
  /** Generation facts for AI origins, as known by the generating client. */
  ai_provenance?: {
    model?: string;
    generated_at?: string;
    generation_id?: string;
  };
  /** Migrated localStorage FSRS state, when this card had one. */
  fsrs?: {
    due_day: number;
    stability: number;
    difficulty: number;
    reps: number;
    lapses: number;
    state: string;
    last_review_day: number;
  };
}

export interface ReviewStats {
  total: number;
  due: { today: number; this_week: number; next_week: number };
  answered: number;
  correct: number;
  streak: number;
  activity: { day: number; answered: number; correct: number }[];
}

export async function fetchQueueCounts(
  signal?: AbortSignal,
): Promise<{ total: number; due: number }> {
  return api.get(`/api/review/queue?counts_only=true&today=${today()}`, { signal });
}

export async function fetchQueue(
  dueOnly = false,
  signal?: AbortSignal,
): Promise<{ cards: ReviewCard[]; total: number; due: number }> {
  return api.get(`/api/review/queue?due_only=${dueOnly}&today=${today()}`, { signal });
}

export async function saveCards(cards: CardToSave[]): Promise<{ cards: ReviewCard[]; created: number; existing: number }> {
  const data = await api.post<{ cards: ReviewCard[]; created: number; existing: number }>('/api/review/cards', { body: { cards, today: today() } });
  notifyQueueChanged();
  return data;
}

export function fetchOralQueue(signal: AbortSignal) {
  return api.get<{ cards: ReviewCard[] }>(`/api/review/oral?today=${today()}`, { signal });
}

export async function gradeCard(id: string, rating: Rating, expectedReps?: number): Promise<ReviewCard> {
  const data = await api.post<{ card: ReviewCard }>(`/api/review/cards/${id}/grade`, {
    body: { rating, today: today(), expected_reps: expectedReps },
  });
  notifyQueueChanged();
  return data.card;
}

export async function deleteCard(id: string): Promise<void> {
  await api.delete(`/api/review/cards/${encodeURIComponent(id)}`);
  notifyQueueChanged();
}

export async function fetchStats(): Promise<ReviewStats> {
  return api.get(`/api/review/stats?today=${today()}`);
}

/** Morning digest (resurfacing): due cards + dormant folders.
 *  Same payload as the MCP `daily_digest` tool. No streak field,
 *  by design: counts and dates only, nothing to protect. */
export interface StaleQueue {
  expired: number;
  unverified: number;
  old_days: number;
  snooze_days: number;
  offset: number;
  items: Array<{ pad_id: string; title: string; reason: 'expired' | 'unverified'; since: string }>;
}

export function fetchStale(offset: number): Promise<StaleQueue> {
  return api.get(`/api/review/stale?offset=${offset}`);
}

export function snoozeStale(id: string) {
  return api.post(`/api/review/stale/${id}/snooze`);
}

export interface DailyDigest {
  stale_knowledge?: StaleQueue;
  today: number;
  generated_at: string;
  review: {
    total: number;
    due_today: number;
    due_this_week: number;
    next_due_day: number | null;
    due_cards: {
      question: string;
      pad_id: string | null;
      pad_title: string | null;
      due_day: number;
      overdue_days: number;
      state: string;
    }[];
    due_cards_truncated?: boolean;
  };
  dormant_folders: {
    folder: string;
    pad_count: number;
    last_touched_at: string;
    days_dormant: number;
    pads: { pad_id: string; title: string; pad_type: string | null; updated_at: string }[];
  }[];
  dormant_folder_count: number;
  dormant_folders_truncated?: boolean;
}

export async function fetchDigest(): Promise<DailyDigest> {
  return api.get(`/api/review/digest?today=${today()}`);
}

export async function saveQuizResults(
  results: { question: string; answer: string; correct: boolean }[],
  padId?: string | null,
  padTitle?: string | null,
  aiProvenance?: CardToSave['ai_provenance'],
): Promise<{ created: number; existing: number; graded: number }> {
  const data = await api.post<{ created: number; existing: number; graded: number }>('/api/review/quiz-results', {
    body: {
      results, pad_id: padId ?? null, pad_title: padTitle ?? null,
      ...(aiProvenance ? { ai_provenance: aiProvenance } : {}),
      today: today(),
    },
  });
  notifyQueueChanged();
  return data;
}

/**
 * One-time migration lookup: the old localStorage map was keyed
 * `${padId}-${index}-${question.slice(0, 16)}` (FlashcardStudio). When a
 * card extracted from the same pad at the same position is saved for the
 * first time, its old schedule travels with it instead of resetting.
 */
export function legacyFsrsState(
  padId: string | undefined,
  index: number,
  question: string,
): CardToSave['fsrs'] | undefined {
  try {
    const raw = localStorage.getItem('alcove-quiz-fsrs');
    if (!raw) return undefined;
    const map = JSON.parse(raw) as Record<string, FSRSCard>;
    const saved = map[`${padId}-${index}-${question.slice(0, 16)}`];
    if (!saved || saved.reps === 0) return undefined;
    return {
      due_day: saved.due,
      stability: saved.stability,
      difficulty: saved.difficulty,
      reps: saved.reps,
      lapses: saved.lapses,
      state: saved.state,
      last_review_day: saved.lastReview,
    };
  } catch {
    return undefined;
  }
}

/** A not-yet-validated quiz question (#496): held client-side until
 *  the user keeps or rejects it. Only a kept draft, posted through
 *  `saveCards`, ever reaches the FSRS queue. */
export interface DraftQuestion {
  format: QuizFormat;
  question: string;
  answer: string;
  pad_id: string | null;
  pad_title: string | null;
  highlight_id: string | null;
  source_excerpt: string;
  format_data: FormatData;
}

export interface QuizGenerateSources {
  pad_ids?: string[];
  highlight_ids?: string[];
  tags?: string[];
  formats?: QuizFormat[];
  max_questions?: number;
  lang?: string;
}

/** Deterministic multi-format quiz draft from highlights/tags/pads
 *  (#496) -- read-only, no FSRS entry until the caller validates and
 *  calls `saveCards` with the kept questions. */
export async function generateQuiz(
  sources: QuizGenerateSources,
): Promise<{ questions: DraftQuestion[]; sources_used: number }> {
  return api.post('/api/review/quiz/generate', { body: sources });
}

export function draftToCard(draft: DraftQuestion): CardToSave {
  return {
    question: draft.question,
    answer: draft.answer,
    pad_id: draft.pad_id,
    pad_title: draft.pad_title,
    source_excerpt: draft.source_excerpt,
    origin: 'generated',
    format: draft.format,
    format_data: draft.format_data,
  };
}

/** Mark (or unmark) an AI-generated card as human-reviewed (#255).
 * The server stamps who/when from the session. */
export async function markCardReviewed(id: string, reviewed: boolean): Promise<ReviewCard> {
  const data = await api.post<{ card: ReviewCard }>(
    `/api/review/cards/${encodeURIComponent(id)}/review-mark`,
    { body: { reviewed } },
  );
  return data.card;
}
