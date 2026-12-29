/**
 * Shared types + the assistant-message renderer for agentic RAG chat:
 * markdown prose and tables (marked + DOMPurify) with [[N]] citation chips.
 * Used by both AIPanel's RAG tab and the full-page ChatView (chantier #16) —
 * extracted here so the two surfaces render identically without copy-pasting
 * the same JSX in two places.
 */
import React from 'react';
import { marked } from 'marked';
import i18n from '../i18n';
import { sanitizeMarkdownHtml } from './markdownSanitize';
import type { AgenticSource, AgenticStep, ChatScope } from './rag';

/**
 * Provenance of one AI-generated answer (#255): what produced it, when,
 * and under which generation id. Every field is optional and only ever
 * filled from facts the client actually knows (selected model, Ollama
 * endpoint, local clock) — unknown fields stay absent, never invented.
 * Persisted with the conversation so a reloaded answer keeps its marking.
 */
export interface AiProvenance {
  filters?: ChatScope;
  model?: string;
  provider?: string;
  generatedAt?: string;
  generationId?: string;
  /** Active persona at generation time (#504) — id for programmatic
   *  checks, name for display; absent means the Default persona (no
   *  addendum), same as before personas existed. */
  personaId?: string;
  personaName?: string;
  /** Traceable human review (#255), server-stamped: who marked this
   *  output as reviewed, and when. Absent = not reviewed (yet). */
  reviewedBy?: string;
  reviewedById?: string;
  reviewedAt?: string;
  /** Answer periphery actually used for this turn (#508): "base"
   *  (library, pre-#508 behaviour, same as absent), "web" (explicit
   *  URLs only) or "both" — library filters above still describe the
   *  library half, never blended with the web half below. */
  answerScope?: 'base' | 'web' | 'both';
  /** Explicit web sources consulted for this answer (#508), kept for
   *  full provenance in the conversation and in a saved pad (#492)
   *  independently of whether a given URL produced a citation. */
  webSources?: { url: string; title?: string; accessedAt?: string }[];
}

export interface Message {
  role: 'user' | 'assistant';
  content: string;
  provenance?: AiProvenance | undefined;
  sources?: RagSource[];
  // Fanout sub-queries the agentic flow generated for this turn.
  subqueries?: string[];
  // Named reasoning-trace steps (chantier #18) — preferred over `subqueries`
  // for display when present; falls back to the plain subqueries list for
  // any code path that hasn't been updated to emit steps.
  steps?: AgenticStep[];
  // Follow-up questions proposed after the answer settled.
  followups?: string[];
}

// Extends AgenticSource — the chat UI and agenticRagChat agree on shape so no
// adapter is needed between them. `n` is present for agentic messages.
export type RagSource = Partial<AgenticSource> & {
  pad_id: string;
  pad_name: string;
  score: number;
};

/** Stamp a fresh generation: selected model via the configured Ollama
 * endpoint, a client-generated id, and the completion time (refreshed by
 * the caller once streaming settles). */
export function newAiProvenance(model?: string): AiProvenance {
  const generationId = typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `gen-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  return {
    ...(model ? { model } : {}),
    provider: 'Ollama',
    generatedAt: new Date().toISOString(),
    generationId,
  };
}

/**
 * Wire shape persisted per message: role/content plus, for assistant
 * answers, the provenance and the cited sources reduced to their
 * references (no chunk excerpts — the pad itself stays the source).
 */
export function serializeMessageForPersistence(msg: Message) {
  return {
    role: msg.role,
    content: msg.content,
    ...(msg.provenance ? { provenance: msg.provenance } : {}),
    ...(msg.sources && msg.sources.length > 0
      ? {
          sources: msg.sources.map(s => ({
            ...(s.n !== undefined ? { n: s.n } : {}),
            pad_id: s.pad_id,
            pad_name: s.pad_name,
            score: s.score,
            ...(s.timestamp_seconds != null ? { timestamp_seconds: s.timestamp_seconds } : {}),
            ...(s.timestamp_label ? { timestamp_label: s.timestamp_label } : {}),
          })),
        }
      : {}),
  };
}

/** Markdown provenance block appended when an AI answer is saved as a pad,
 * so the marking travels with the content instead of staying in the chat. */
export function aiProvenanceMarkdown(msg: Message): string {
  const prov = msg.provenance;
  const parts = [i18n.t('ai.generatedByAi')];
  if (prov?.model) parts.push(prov.provider ? `${prov.model} (${prov.provider})` : prov.model);
  else if (prov?.provider) parts.push(prov.provider);
  // Persona used for this answer (#504): stated whenever provenance is
  // known at all (absent personaName = the Default persona, no
  // addendum — true for every answer generated before #504 too). A
  // fully unknown provenance (legacy answer, `!prov` below) states that
  // instead of guessing a persona.
  if (prov) parts.push(i18n.t('ai.provenancePersona', { persona: prov.personaName || i18n.t('ai.personaDefaultName') }));
  if (prov?.generatedAt) {
    const d = new Date(prov.generatedAt);
    if (!Number.isNaN(d.getTime())) {
      parts.push(d.toLocaleString(i18n.language, { dateStyle: 'medium', timeStyle: 'short' }));
    }
  }
  if (msg.sources && msg.sources.length > 0) {
    parts.push(i18n.t('ai.provenanceSources', { count: msg.sources.length }));
  }
  if (prov?.generationId) parts.push(i18n.t('ai.provenanceId', { id: prov.generationId }));
  if (prov?.reviewedAt) {
    const d = new Date(prov.reviewedAt);
    parts.push(i18n.t('ai.reviewedBy', {
      name: prov.reviewedBy || i18n.t('ai.reviewedUnknown'),
      date: Number.isNaN(d.getTime()) ? prov.reviewedAt
        : d.toLocaleString(i18n.language, { dateStyle: 'medium', timeStyle: 'short' }),
    }));
  }
  if (!prov) parts.push(i18n.t('ai.provenanceDetailsUnknown'));
  return `\n\n---\n\n## ${i18n.t('ai.notebookProvenance')}\n\n${parts.join(' · ')}\n`;
}

/** Provenance block for a generated output saved into a pad (research
 * note, digest, inserted flashcards/diagram, daily-note summary), so
 * the marking travels with the content instead of staying in the UI. */
export function aiOutputProvenanceMarkdown(prov?: AiProvenance): string {
  return aiProvenanceMarkdown({
    role: 'assistant', content: '', provenance: prov,
  });
}

export function filterThinkBlocks(text: string): string {
  return text.replace(/<think>[\s\S]*?<\/think>/g, '').trim();
}

const CITATION_RE = /\[\[(\d{1,3})\]\]/g;

/**
 * Check the [[N]] markers of an answer against the sources it was given.
 * `valid` are numbers that exist in `sources`; `invalid` are references the
 * model invented. Messages without numbered sources are not verifiable.
 */
export function analyzeCitations(
  text: string,
  sources: ReadonlyArray<{ n?: number }> | undefined,
): { verifiable: boolean; valid: number[]; invalid: number[] } {
  const known = new Set((sources ?? []).map(s => s.n).filter((n): n is number => typeof n === 'number'));
  if (known.size === 0) return { verifiable: false, valid: [], invalid: [] };
  const valid = new Set<number>();
  const invalid = new Set<number>();
  for (const match of text.matchAll(CITATION_RE)) {
    const n = parseInt(match[1] ?? '', 10);
    (known.has(n) ? valid : invalid).add(n);
  }
  return { verifiable: true, valid: [...valid].sort((a, b) => a - b), invalid: [...invalid].sort((a, b) => a - b) };
}

/**
 * Render an assistant message that embeds [[N]] citation markers as a mix of
 * plain text spans and small clickable chips. Each chip scrolls the sources
 * drawer to entry #N and briefly highlights it. When `knownSources` is given,
 * a marker that points to no listed source is NOT rendered as a clickable
 * reference: it is shown as an explicit "unverified" mark instead.
 */
export function renderWithCitations(
  text: string,
  onCite: (n: number) => void,
  knownSources?: ReadonlySet<number>,
): React.ReactNode {
  const parts: React.ReactNode[] = [];
  const re = new RegExp(CITATION_RE.source, 'g');
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) parts.push(text.slice(last, m.index));
    const n = parseInt(m[1] ?? '', 10);
    if (knownSources && !knownSources.has(n)) {
      parts.push(
        <span
          key={`c${m.index}`}
          className="ai-msg__cite ai-msg__cite--invalid"
          role="img"
          aria-label={i18n.t('ai.citationNoSourceLabel', { number: n })}
          title={i18n.t('ai.citationNoSourceTitle', { number: n })}
        >
          ?
        </span>
      );
    } else {
      parts.push(
        <button
          key={`c${m.index}`}
          type="button"
          className="ai-msg__cite"
          onClick={() => onCite(n)}
          title={i18n.t('ai.sourceNumber', { number: n })}
          aria-label={i18n.t('ai.sourceNumber', { number: n })}
        >
          {n}
        </button>
      );
    }
    last = m.index + m[0].length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

export interface ChatCiteHandlers {
  onCite: (n: number) => void;
  knownSources?: ReadonlySet<number> | undefined;
}

/** Split one markdown table row on unescaped pipes, dropping the optional
 * leading/trailing pipe. Returns null for a line with no pipe at all. */
function splitTableRow(line: string): string[] | null {
  const cells: string[] = [];
  let cur = '';
  let sawPipe = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (ch === '\\' && line[i + 1] === '|') { cur += '\\|'; i++; continue; }
    if (ch === '|') { sawPipe = true; cells.push(cur); cur = ''; continue; }
    cur += ch;
  }
  if (!sawPipe) return null;
  cells.push(cur);
  if (cells.length > 1 && cells[0]?.trim() === '') cells.shift();
  if (cells.length > 1 && cells[cells.length - 1]?.trim() === '') cells.pop();
  return cells;
}

/**
 * A top-level GFM table starts at `lines[i]` when the header row and the
 * delimiter row below it agree on the column count and at least one body
 * row follows. Returns the exclusive end line index, or null. Indented
 * tables (nested in a list or blockquote) are not segmented: the prose
 * markdown renderer nests them correctly and wraps them for scrolling.
 */
function tableBlockEnd(lines: string[], i: number): number | null {
  const header = lines[i];
  const delimiter = lines[i + 1];
  if (!header || !delimiter) return null;
  if (/^\s/.test(header) || /^\s/.test(delimiter)) return null;
  const headerCells = splitTableRow(header);
  const delimiterCells = splitTableRow(delimiter);
  if (!headerCells || !delimiterCells) return null;
  if (headerCells.length !== delimiterCells.length) return null;
  if (!delimiterCells.every(c => /^:?-+:?$/.test(c.trim()))) return null;
  let end = i + 2;
  while (end < lines.length && lines[end]?.trim() !== '' && lines[end]?.includes('|')) end++;
  return end > i + 2 ? end : null;
}

/**
 * A header + delimiter pair with no body row yet (streaming, or followed by
 * prose without a pipe). marked would render an empty table, or swallow the
 * following prose line as a body row; lot 19 kept this literal, so these two
 * lines are segmented out and shown as plain text until a body row arrives.
 */
function isPendingTableHeader(lines: string[], i: number): boolean {
  const header = lines[i];
  const delimiter = lines[i + 1];
  if (!header || !delimiter) return false;
  if (/^\s/.test(header) || /^\s/.test(delimiter)) return false;
  const headerCells = splitTableRow(header);
  const delimiterCells = splitTableRow(delimiter);
  if (!headerCells || !delimiterCells) return false;
  if (headerCells.length !== delimiterCells.length) return false;
  if (!delimiterCells.every(c => /^:?-+:?$/.test(c.trim()))) return false;
  const next = lines[i + 2];
  return next === undefined || next.trim() === '' || !next.includes('|');
}

const EXTERNAL_HREF_RE = /^(?:https?:)?\/\//i;

/**
 * Post-sanitize decoration of rendered chat markdown, on the parsed DOM so
 * nothing here can reintroduce markup the sanitizer removed:
 * - [[N]] markers in text nodes become the same citation chips as before
 *   (valid: clickable, invented: inert "?"), everywhere except inside code
 *   spans / code blocks, where the model quoted them literally. Inside a
 *   link the chip is a span (no nested anchors) the click handler intercepts.
 * - External links open in a new tab with rel="noopener noreferrer"
 *   (DOMPurify strips target/rel from the source, so this is set here).
 * - Tables rendered by the prose pipeline (nested in a list/blockquote)
 *   get the same bounded horizontal scroll box as segmented tables.
 * - Code blocks become keyboard-focusable scroll regions; images lazy-load.
 */
function decorateChatHtml(html: string, cite: ChatCiteHandlers | undefined, wrapTables: boolean): string {
  if (typeof DOMParser === 'undefined') return html;
  const doc = new DOMParser().parseFromString(html, 'text/html');
  if (cite) {
    const walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT);
    const textNodes: Text[] = [];
    let node: Node | null;
    while ((node = walker.nextNode()) !== null) {
      const text = node as Text;
      if (!text.data.includes('[[')) continue;
      if (text.parentElement?.closest('code, pre, script, style, textarea')) continue;
      textNodes.push(text);
    }
    for (const text of textNodes) {
      const inLink = text.parentElement?.closest('a') !== null;
      const frag = doc.createDocumentFragment();
      const re = new RegExp(CITATION_RE.source, 'g');
      let last = 0;
      let m: RegExpExecArray | null;
      while ((m = re.exec(text.data)) !== null) {
        if (m.index > last) frag.appendChild(doc.createTextNode(text.data.slice(last, m.index)));
        const n = parseInt(m[1] ?? '', 10);
        if (cite.knownSources && !cite.knownSources.has(n)) {
          const mark = doc.createElement('span');
          mark.className = 'ai-msg__cite ai-msg__cite--invalid';
          mark.setAttribute('role', 'img');
          mark.setAttribute('aria-label', i18n.t('ai.citationNoSourceLabel', { number: n }));
          mark.title = i18n.t('ai.citationNoSourceTitle', { number: n });
          mark.textContent = '?';
          frag.appendChild(mark);
        } else if (inLink) {
          const chip = doc.createElement('span');
          chip.className = 'ai-msg__cite';
          chip.setAttribute('data-rag-cite', String(n));
          chip.title = i18n.t('ai.sourceNumber', { number: n });
          chip.textContent = String(n);
          frag.appendChild(chip);
        } else {
          const chip = doc.createElement('a');
          chip.className = 'ai-msg__cite';
          chip.setAttribute('href', `#rag-cite-${n}`);
          chip.title = i18n.t('ai.sourceNumber', { number: n });
          chip.setAttribute('aria-label', i18n.t('ai.sourceNumber', { number: n }));
          chip.textContent = String(n);
          frag.appendChild(chip);
        }
        last = m.index + m[0].length;
      }
      if (last < text.data.length) frag.appendChild(doc.createTextNode(text.data.slice(last)));
      text.replaceWith(frag);
    }
  }
  for (const anchor of doc.querySelectorAll('a[href]')) {
    const href = anchor.getAttribute('href') ?? '';
    const citeMatch = href.match(/^#rag-cite-(\d{1,3})$/);
    if (cite && citeMatch) {
      // A chip the model wrote as a markdown link gets the chip treatment too.
      const n = parseInt(citeMatch[1] ?? '', 10);
      anchor.classList.add('ai-msg__cite');
      anchor.setAttribute('title', i18n.t('ai.sourceNumber', { number: n }));
      anchor.setAttribute('aria-label', i18n.t('ai.sourceNumber', { number: n }));
    } else if (EXTERNAL_HREF_RE.test(href)) {
      anchor.setAttribute('target', '_blank');
      anchor.setAttribute('rel', 'noopener noreferrer');
    }
  }
  if (wrapTables) {
    for (const table of doc.querySelectorAll('table')) {
      const wrap = doc.createElement('div');
      wrap.className = 'ai-msg__table-wrap';
      wrap.setAttribute('role', 'region');
      wrap.setAttribute('aria-label', i18n.t('ai.tableRegionLabel'));
      wrap.tabIndex = 0;
      table.replaceWith(wrap);
      wrap.appendChild(table);
    }
  }
  // A forbidden <form> keeps its children: drop any interactive control the
  // model emitted, except the disabled task-list checkboxes marked creates.
  for (const el of doc.querySelectorAll('input:not([type="checkbox"]), button, select, textarea')) el.remove();
  for (const pre of doc.querySelectorAll('pre')) pre.tabIndex = 0;
  for (const img of doc.querySelectorAll('img')) {
    img.setAttribute('loading', 'lazy');
    img.setAttribute('decoding', 'async');
  }
  return doc.body.innerHTML;
}

/**
 * Render one markdown chunk through the repo's existing pipeline (marked +
 * DOMPurify via sanitizeMarkdownHtml, same as DocumentPad and GuestPage).
 * `breaks` keeps single newlines as line breaks, as chat prose rendered
 * before markdown support. The sanitizer additionally forbids `style`/`id`
 * (a model answer must not overlay the app or spoof source anchors) and
 * `form` (no credential-shaped UI inside a bubble); script/event-handler/
 * javascript: payloads are stripped by DOMPurify as everywhere else.
 */
// Settled messages re-render on every keystroke in the chat input
// and every streamed chunk of the next answer; without a cache each
// of those re-ran marked + DOMPurify over the whole conversation
// (measured ~43 ms per keystroke with 30 long messages, fluidity
// lot 2026-12-20). The HTML depends only on the markdown, the table
// wrapping, the known citation numbers and the UI language (chip
// labels), so it is cacheable verbatim. Bounded LRU: streaming
// intermediate versions evict themselves instead of growing forever.
const chatHtmlCache = new Map<string, string>();
const CHAT_HTML_CACHE_MAX = 128;

function markdownToChatHtml(md: string, cite: ChatCiteHandlers | undefined, wrapTables: boolean): string {
  const citeKey = cite
    ? (cite.knownSources ? [...cite.knownSources].sort((a, b) => a - b).join(',') : 'all')
    : 'nocite';
  const key = `${i18n.language}|${wrapTables ? 'w' : 't'}|${citeKey}|${md}`;
  const cached = chatHtmlCache.get(key);
  if (cached !== undefined) {
    chatHtmlCache.delete(key);
    chatHtmlCache.set(key, cached);
    return cached;
  }
  const raw = marked.parse(md, { async: false, breaks: true, gfm: true }) as string;
  const clean = sanitizeMarkdownHtml(raw, {
    FORBID_ATTR: ['style', 'id'],
    FORBID_TAGS: ['form'],
  });
  const html = decorateChatHtml(clean, cite, wrapTables);
  if (md.length <= 20_000) {
    chatHtmlCache.set(key, html);
    if (chatHtmlCache.size > CHAT_HTML_CACHE_MAX) {
      const oldest = chatHtmlCache.keys().next().value;
      if (oldest !== undefined) chatHtmlCache.delete(oldest);
    }
  }
  return html;
}

function citeClickHandler(cite: ChatCiteHandlers | undefined) {
  if (!cite) return undefined;
  return (e: React.MouseEvent<HTMLDivElement>) => {
    const target = e.target as HTMLElement;
    const chip = target.closest?.('a[href^="#rag-cite-"], [data-rag-cite]');
    if (!chip) return;
    e.preventDefault();
    const n = chip.getAttribute('data-rag-cite')
      ?? chip.getAttribute('href')?.slice('#rag-cite-'.length)
      ?? '';
    cite.onCite(parseInt(n, 10));
  };
}

/** One top-level table block in its own bounded horizontal scroll box, so a
 * wide table never drags the chat sideways on a phone. */
function renderTableBlock(md: string, key: string, cite?: ChatCiteHandlers): React.ReactNode {
  return (
    <div
      key={key}
      className="ai-msg__table-wrap"
      role="region"
      aria-label={i18n.t('ai.tableRegionLabel')}
      tabIndex={0}
      onClick={citeClickHandler(cite)}
      // Sanitized above with DOMPurify, same pipeline as DocumentPad.
      dangerouslySetInnerHTML={{ __html: markdownToChatHtml(md, cite, false) }}
    />
  );
}

/** Assistant prose as real markdown: headings, lists, emphasis, code,
 * blockquotes, links — matte tool density, styled by .ai-msg__md. */
function renderProseBlock(md: string, key: string, cite?: ChatCiteHandlers): React.ReactNode {
  return (
    <div
      key={key}
      className="ai-msg__md"
      onClick={citeClickHandler(cite)}
      // Sanitized above with DOMPurify, same pipeline as DocumentPad.
      dangerouslySetInnerHTML={{ __html: markdownToChatHtml(md, cite, true) }}
    />
  );
}

/**
 * Render an assistant chat message as markdown. Top-level GFM tables are
 * segmented into their scroll box (lot 19, unchanged behaviour including the
 * header-only streaming fallback); everything else — headings, lists, bold,
 * code blocks, links — renders as markdown instead of raw source. Tables
 * inside fenced code blocks stay literal. Without `cite` handlers (AIPanel's
 * classic chat, no sources), [[N]] markers stay literal text as before.
 */
export function renderChatContent(text: string, cite?: ChatCiteHandlers): React.ReactNode {
  if (text.trim() === '') return text;
  const lines = text.split('\n');
  type Segment = { kind: 'prose' | 'table' | 'pending'; body: string };
  const segments: Segment[] = [];
  let buf: string[] = [];
  let fence: string | null = null;
  const flush = () => {
    if (buf.length > 0) segments.push({ kind: 'prose', body: buf.join('\n') });
    buf = [];
  };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i] ?? '';
    const fenceMatch = line.match(/^\s*(```+|~~~+)/);
    if (fenceMatch) {
      const marker = fenceMatch[1]?.[0] ?? '`';
      if (fence === null) fence = marker;
      else if (fence === marker) fence = null;
      buf.push(line);
      continue;
    }
    if (fence === null) {
      const end = tableBlockEnd(lines, i);
      if (end !== null) {
        flush();
        segments.push({ kind: 'table', body: lines.slice(i, end).join('\n') });
        i = end - 1;
        continue;
      }
      if (isPendingTableHeader(lines, i)) {
        flush();
        segments.push({ kind: 'pending', body: lines.slice(i, i + 2).join('\n') });
        i += 1;
        continue;
      }
    }
    buf.push(line);
  }
  flush();
  return segments.map((seg, idx) => {
    if (seg.kind === 'table') return renderTableBlock(seg.body, `t${idx}`, cite);
    // The blank lines that separated prose from a table are layout the
    // neighbouring block now owns (its margins); keep the rest exact.
    let body = seg.body;
    if (idx > 0) body = body.replace(/^\n+/, '');
    if (idx < segments.length - 1) body = body.replace(/\n+$/, '');
    if (body.trim() === '') return null;
    if (seg.kind === 'pending') {
      return (
        <div key={`w${idx}`} className="ai-msg__md ai-msg__md--plain">
          {cite ? renderWithCitations(body, cite.onCite, cite.knownSources) : body}
        </div>
      );
    }
    return renderProseBlock(body, `p${idx}`, cite);
  });
}
