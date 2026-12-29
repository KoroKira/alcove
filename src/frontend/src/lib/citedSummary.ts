/**
 * Cited summary (#489): client-side draft, server-side truth.
 *
 * Ollama runs only through the same local/same-origin proxy every other
 * AI action uses (`oneShotLocalOllama`, see `hooks/useOllama.ts`) --
 * never an external provider, and the proxy already enforces a context
 * cap, a request-size cap and an upstream timeout, failing explicitly
 * (thrown error) when Ollama is unreachable.
 *
 * The draft this module builds is NOT the summary: every claimed quote
 * is re-checked against the pad's own stored content by the backend
 * (`services/cited_summary.py`) before anything is persisted. A quote
 * that doesn't exist verbatim in the source never survives -- the
 * bullet carrying it is dropped there, not here. This module only
 * keeps a cheap client-side pre-filter (`preCheckDraft`) so an obviously
 * broken draft doesn't even reach the network round trip.
 */
import { oneShotLocalOllama } from '../hooks/useOllama';
import { apiFetch } from '../api/client';

export const MAX_SOURCE_CHARS = 8000;
export const MAX_DRAFT_BULLETS = 10;
export const MAX_QUOTES_PER_BULLET = 3;
export const MIN_QUOTE_CHARS = 6;
export const MAX_QUOTE_CHARS = 400;
export const MAX_BULLET_TEXT_CHARS = 300;

export interface CitedBulletDraft {
  text: string;
  quotes: string[];
}

export interface CitedSummaryDraft {
  model: string;
  bullets: CitedBulletDraft[];
}

export interface CitedCitation {
  quote: string;
  prefix: string;
  suffix: string;
  start: number;
  end: number;
}

export interface CitedBullet {
  text: string;
  citations: CitedCitation[];
}

export interface CitedSummaryVersion {
  version: number;
  model: string;
  status: 'ok' | 'insufficient';
  coverage: { cited: number; total: number };
  rejected: number;
  created_at: string | null;
  short?: CitedBullet[];
  detailed?: CitedBullet[];
}

function stripThink(raw: string): string {
  return raw.replace(/<think>[\s\S]*?<\/think>/g, '').trim();
}

/** Pull the first JSON object out of a tolerant model reply. */
function extractJsonObject(raw: string): Record<string, unknown> {
  const cleaned = stripThink(raw);
  const start = cleaned.indexOf('{');
  const end = cleaned.lastIndexOf('}') + 1;
  if (start < 0 || end <= start) return {};
  try { return JSON.parse(cleaned.slice(start, end)); } catch { return {}; }
}

export function buildCitedSummaryPrompt(content: string, lang: 'fr' | 'en'): string {
  const body = content.slice(0, MAX_SOURCE_CHARS);
  return lang === 'fr'
    ? `Tu résumes un document en points clés. Pour CHAQUE point, cite un extrait EXACT `
      + `(copié mot pour mot, sans le reformuler ni le raccourcir) du texte source ci-dessous qui le prouve. `
      + `N'invente jamais un extrait : s'il n'existe pas mot pour mot dans le texte, n'écris pas ce point. `
      + `Réponds UNIQUEMENT en JSON de cette forme, sans aucun texte autour :\n`
      + `{"bullets":[{"text":"point clé concis","quotes":["extrait exact copié du texte"]}]}\n`
      + `Maximum ${MAX_DRAFT_BULLETS} points, chaque extrait entre ${MIN_QUOTE_CHARS} et ${MAX_QUOTE_CHARS} `
      + `caractères, copié caractère pour caractère depuis le texte source.\n\n`
      + `Texte source :\n${body}`
    : `You summarize a document into key points. For EACH point, quote an EXACT excerpt `
      + `(copied verbatim, not paraphrased or shortened) from the source text below that proves it. `
      + `Never invent an excerpt: if it does not exist word for word in the text, drop that point. `
      + `Reply ONLY with JSON shaped exactly like this, no surrounding text:\n`
      + `{"bullets":[{"text":"concise key point","quotes":["exact excerpt copied from the text"]}]}\n`
      + `Maximum ${MAX_DRAFT_BULLETS} points, each quote between ${MIN_QUOTE_CHARS} and ${MAX_QUOTE_CHARS} `
      + `characters, copied character for character from the source text.\n\n`
      + `Source text:\n${body}`;
}

/** Cheap client-side filter: drops anything the server would reject
 * outright anyway (wrong shape, caps, or a quote not actually present
 * in the content sent to the model). This is a pre-filter only -- the
 * backend re-locates and re-verifies every surviving quote itself. */
export function parseCitedSummaryDraft(raw: string, sourceSentToModel: string): CitedBulletDraft[] {
  const obj = extractJsonObject(raw);
  const rawBullets = Array.isArray(obj.bullets) ? obj.bullets : [];
  const bullets: CitedBulletDraft[] = [];
  for (const entry of rawBullets.slice(0, MAX_DRAFT_BULLETS)) {
    if (!entry || typeof entry !== 'object') continue;
    const text = typeof (entry as { text?: unknown }).text === 'string'
      ? (entry as { text: string }).text.trim().slice(0, MAX_BULLET_TEXT_CHARS)
      : '';
    const rawQuotes = Array.isArray((entry as { quotes?: unknown }).quotes)
      ? (entry as { quotes: unknown[] }).quotes
      : [];
    const quotes = rawQuotes
      .filter((q): q is string => typeof q === 'string')
      .map(q => q.trim())
      .filter(q => q.length >= MIN_QUOTE_CHARS && q.length <= MAX_QUOTE_CHARS
        && sourceSentToModel.includes(q))
      .slice(0, MAX_QUOTES_PER_BULLET);
    if (text && quotes.length > 0) bullets.push({ text, quotes });
  }
  return bullets;
}

/** Fetch the pad's own content (server-side, bounded) to build the prompt from. */
export async function fetchCitedSummarySource(padId: string): Promise<string> {
  const resp = await apiFetch(`/api/ai/cited-summary/${padId}/source`, { credentials: 'include' });
  if (!resp.ok) throw new Error(`cited-summary source fetch failed (${resp.status})`);
  const j = await resp.json();
  return typeof j.content === 'string' ? j.content : '';
}

/** Run the local model once and turn its reply into a draft. Throws the
 * same explicit error `oneShotLocalOllama` throws when Ollama is
 * unreachable, over capacity or returns a non-2xx status -- callers
 * must show that failure, never fall back to an uncited summary. */
export async function generateCitedSummaryDraft(
  model: string, content: string, lang: 'fr' | 'en', timeoutMs = 60_000,
): Promise<CitedSummaryDraft> {
  const source = content.slice(0, MAX_SOURCE_CHARS);
  const prompt = buildCitedSummaryPrompt(content, lang);
  const raw = await oneShotLocalOllama(
    model, [{ role: 'user', content: prompt }], { format: 'json', timeoutMs },
  );
  return { model, bullets: parseCitedSummaryDraft(raw, source) };
}

export async function getCitedSummary(
  padId: string,
): Promise<{ latest: CitedSummaryVersion | null; history: CitedSummaryVersion[] }> {
  const resp = await apiFetch(`/api/ai/cited-summary/${padId}`, { credentials: 'include' });
  if (!resp.ok) throw new Error(`cited-summary fetch failed (${resp.status})`);
  return resp.json();
}

export async function postCitedSummaryDraft(
  padId: string, draft: CitedSummaryDraft,
): Promise<CitedSummaryVersion> {
  const resp = await apiFetch(`/api/ai/cited-summary/${padId}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify(draft),
  });
  if (!resp.ok) {
    const detail = await resp.json().catch(() => ({}));
    throw new Error(detail.detail || `cited-summary generation failed (${resp.status})`);
  }
  return resp.json();
}
