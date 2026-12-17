/**
 * Shared types + the [[N]] citation renderer for agentic RAG chat messages.
 * Used by both AIPanel's RAG tab and the full-page ChatView (chantier #16) —
 * extracted here so the two surfaces render identically without copy-pasting
 * the same ~150 lines of JSX in two places.
 */
import React from 'react';
import { marked } from 'marked';
import i18n from '../i18n';
import { sanitizeMarkdownHtml } from './markdownSanitize';
import type { AgenticSource, AgenticStep } from './rag';

export interface Message {
  role: 'user' | 'assistant';
  content: string;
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
 * A GFM table starts at `lines[i]` when the header row and the delimiter
 * row below it agree on the column count and at least one body row
 * follows. Anything else (delimiter mismatch, header-only while streaming,
 * indented code) stays plain text, exactly as it rendered before tables
 * were supported. Returns the exclusive end line index, or null.
 */
function tableBlockEnd(lines: string[], i: number): number | null {
  const header = lines[i];
  const delimiter = lines[i + 1];
  if (!header || !delimiter) return null;
  if (/^( {4}|\t)/.test(header) || /^( {4}|\t)/.test(delimiter)) return null;
  const headerCells = splitTableRow(header);
  const delimiterCells = splitTableRow(delimiter);
  if (!headerCells || !delimiterCells) return null;
  if (headerCells.length !== delimiterCells.length) return null;
  if (!delimiterCells.every(c => /^:?-+:?$/.test(c.trim()))) return null;
  let end = i + 2;
  while (end < lines.length && lines[end]?.trim() !== '' && lines[end]?.includes('|')) end++;
  return end > i + 2 ? end : null;
}

function escapeAttr(value: string): string {
  return value.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
}

/**
 * Rewrite [[N]] markers inside a table block so they survive the markdown
 * pipeline as the same chips the prose renderer emits: valid references
 * become in-page links the wrapper's click handler intercepts, invented
 * ones become the inert "?" mark. Markers inside `code spans` are left
 * literal, matching how the model quoted them.
 */
function citationsToTableMarkdown(md: string, knownSources?: ReadonlySet<number>): string {
  return md.split(/(`+[^`]*?`+)/g).map((part, idx) => {
    if (idx % 2 === 1) return part; // code span, verbatim
    return part.replace(CITATION_RE, (_m, digits: string) => {
      const n = parseInt(digits, 10);
      if (knownSources && !knownSources.has(n)) {
        const label = escapeAttr(i18n.t('ai.citationNoSourceLabel', { number: n }));
        const title = escapeAttr(i18n.t('ai.citationNoSourceTitle', { number: n }));
        return `<span class="ai-msg__cite ai-msg__cite--invalid" role="img" aria-label="${label}" title="${title}">?</span>`;
      }
      return `[${n}](#rag-cite-${n})`;
    });
  }).join('');
}

/**
 * Render one markdown table block through the repo's existing pipeline
 * (marked + DOMPurify via sanitizeMarkdownHtml, same as DocumentPad and
 * GuestPage) inside its own horizontal scroll box, so a wide table never
 * drags the chat sideways on a phone. The only post-sanitize edit adds
 * the citation chip class/label to the anchors generated above; the
 * number is digits-only and the label is attribute-escaped.
 */
function renderTableBlock(md: string, key: string, cite?: ChatCiteHandlers): React.ReactNode {
  const source = cite ? citationsToTableMarkdown(md, cite.knownSources) : md;
  let html = sanitizeMarkdownHtml(marked.parse(source, { async: false }) as string);
  if (cite) {
    html = html.replace(/<a href="#rag-cite-(\d{1,3})">/g, (_m, digits: string) => {
      const n = parseInt(digits, 10);
      const label = escapeAttr(i18n.t('ai.sourceNumber', { number: n }));
      return `<a class="ai-msg__cite" href="#rag-cite-${n}" title="${label}" aria-label="${label}">`;
    });
  }
  const onClick = cite
    ? (e: React.MouseEvent<HTMLDivElement>) => {
        const anchor = (e.target as HTMLElement).closest?.('a[href^="#rag-cite-"]');
        if (!anchor) return;
        e.preventDefault();
        cite.onCite(parseInt(anchor.getAttribute('href')?.slice('#rag-cite-'.length) ?? '', 10));
      }
    : undefined;
  return (
    <div
      key={key}
      className="ai-msg__table-wrap"
      role="region"
      aria-label={i18n.t('ai.tableRegionLabel')}
      tabIndex={0}
      onClick={onClick}
      // Sanitized above with DOMPurify, same pipeline as DocumentPad.
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}

/**
 * Render an assistant chat message: prose stays plain text with [[N]]
 * citation chips (unchanged), but GFM markdown tables become real tables
 * instead of raw pipes. Tables inside fenced code blocks stay literal.
 * Without `cite` handlers (AIPanel's classic chat, no sources), markers
 * stay literal text as before.
 */
export function renderChatContent(text: string, cite?: ChatCiteHandlers): React.ReactNode {
  const lines = text.split('\n');
  type Segment = { kind: 'text' | 'table'; body: string };
  const segments: Segment[] = [];
  let buf: string[] = [];
  let fence: string | null = null;
  const flush = () => {
    if (buf.length > 0) segments.push({ kind: 'text', body: buf.join('\n') });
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
    }
    buf.push(line);
  }
  flush();
  if (!segments.some(s => s.kind === 'table')) {
    return cite ? renderWithCitations(text, cite.onCite, cite.knownSources) : text;
  }
  return segments.map((seg, idx) => {
    if (seg.kind === 'table') return renderTableBlock(seg.body, `t${idx}`, cite);
    // The blank lines that separated prose from the table are layout the
    // table box now owns (its margins); keep the rest of the prose exact.
    let body = seg.body;
    if (idx > 0) body = body.replace(/^\n+/, '');
    if (idx < segments.length - 1) body = body.replace(/\n+$/, '');
    if (body === '') return null;
    return (
      <React.Fragment key={`p${idx}`}>
        {cite ? renderWithCitations(body, cite.onCite, cite.knownSources) : body}
      </React.Fragment>
    );
  });
}
