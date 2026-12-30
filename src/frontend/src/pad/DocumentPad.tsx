import { highlightSelection, locateHighlight, previewHighlight, type Highlight } from '../lib/highlights';
import { appendUnique, pageUrl, type ListPage } from '../lib/listPage';
import React, { useState, useEffect, useRef, useCallback, useMemo, Suspense } from 'react';
import { Reader } from './Reader';
import { useTranslation } from 'react-i18next';
// Monaco (2.76 MB raw) is a separate lazy chunk behind
// MonacoEditorPane (perf lot 2026-12-19): preview-only reading never
// downloads the editor, and its hash stays stable across
// DocumentPad changes. Only types are imported here.
import type * as monaco from 'monaco-editor/esm/vs/editor/editor.api';
import { lazyWithRetry } from '../lib/lazyWithRetry';

const Editor = lazyWithRetry(() => import('./MonacoEditorPane'), 'MonacoEditorPane');
import { marked } from 'marked';
import { sanitizeMarkdownHtml, sanitizeMermaidSvg } from '../lib/markdownSanitize';
import { mermaidThemeVariables } from '../lib/mermaidTheme';
import { editorFontSize } from '../lib/visualViewport';
import { Link, History, Bookmark, Download, FileText, List, Maximize2, Minimize2, BookOpen, Save, Play, Globe, Terminal, ExternalLink, MessageSquare, MoreHorizontal, Blocks } from 'lucide-react';
import { useRelatedPads } from '../hooks/useRelatedPads';
import { useRetryOnReconnect } from '../hooks/useRetryOnReconnect';
import { findTransclusionTargets, parseWikiLink, resolveWikiLink } from '../lib/wikilinks';
import {
  findSyncBlockRefs, syncBlockIdFromName, syncBlockSyntax,
  type ResolvedSyncBlock,
} from '../lib/syncBlocks';
import { PageBlocks, validPageTag } from './PageBlocks';
import SyncBlockDialog from './SyncBlockDialog';
import { enqueueSerializedSave } from '../lib/saveQueue';
import { saveDocumentAfterConflict } from '../lib/conflictSave';
import { readVideoMeta, stripVideoMeta, parseTimestamp, replaceReportBody } from '../lib/videoMeta';
import { createManualSnapshot } from '../lib/manualSnapshot';
import { downloadMarkdown, escapeHtmlText } from '../lib/exportUtils';
import { previewDelayMs } from '../lib/previewDelay';
import { addHeadingIds, extractToc } from '../lib/documentToc';
import { deckToken, extractBlockWidgets, habitToken, maskCode, mermaidToken } from '../lib/documentBlocks';
import { extractLinks, linkLabelsIn } from '../lib/documentLinks';
import {
  calloutPlaceholderEntries,
  mathPlaceholderEntries,
  restorePlaceholders,
} from '../lib/previewPlaceholders';
import { reloadRestoredDocument } from '../lib/restoredDocument';
import VideoEmbed, { VideoEmbedHandle } from '../ui/VideoEmbed';
import ListenButton from '../ui/ListenButton';
import PadStudio from '../ui/PadStudio';
import RelatedPadsPanel from '../ui/RelatedPadsPanel';
import ProvenanceLine from '../ui/ProvenanceLine';
import VerificationPanel from '../ui/VerificationPanel';
import { Button, Dialog, EmptyState, IconButton, Input, Menu, Skeleton, useConfirm, useToast, type MenuItem } from '../ui/primitives';
import { apiFetch, apiV1, type PadRole } from '../api/client';
import {
  anchorFromPreviewSelection, buildAnchor, plainQuote, resolveAnchor,
  type AnchorResolution, type TextAnchor,
} from '../lib/commentAnchors';

/** Server-persisted video block: transcript segments + chapters + language.
 * Distinct from `readVideoMeta` (which parses the inline HTML comment): this
 * one carries the heavy `transcript_segments` array needed to re-run
 * /api/ai/video-report from a Regenerate click. Loaded from
 * pad.data.video (see pad_router `/{id}/video-meta`). */
interface StoredVideoBundle {
  video_id?: string | null;
  url?: string | null;
  thumbnail?: string | null;
  duration?: number | null;
  author?: string | null;
  chapters?: Array<{ title: string; start_time?: number | null; end_time?: number | null }> | null;
  transcript_segments?: Array<{ start: number; end: number; text: string; speaker?: string | null }> | null;
  language?: string | null;
  diarized?: boolean | null;
}
import { findUserTemplate, saveUserTemplate } from '../constants/userTemplates';
import { registerSlashCommands } from '../lib/slashCommands';
import {
  advanceLocalDocumentDraftVersion,
  clearLocalDocumentDraft,
  readLocalDocumentDraft,
  writeLocalDocumentDraft,
  type LocalDocumentDraft,
} from '../lib/documentDraft';
import HistoryPanel from './HistoryPanel';
import './DocumentPad.scss';
import { Tab } from '../hooks/usePadTabs';

interface Backlink { id: string; display_name: string; pad_type: string; }
interface Transcluded { [padId: string]: string; }

interface Props {
  padId: string;
  theme?: 'light' | 'dark';
  globalThemeDark?: boolean;
  /** 'markdown' (default) or 'latex' for LaTeX/Overleaf mode */
  format?: 'markdown' | 'latex';
  tabs?: Tab[];
  onSelectPad?: (padId: string) => void;
  focusMode?: boolean;
  onToggleFocus?: () => void;
  /** Opens presentation mode for this document (issue #71). */
  onPresent?: () => void;
  pendingContent?: string | null;
  onContentLoaded?: () => void;
  onContentChange?: (content: string) => void;
  /** When set, appends this string to the editor content (then resets to null) */
  contentToAppend?: string | null;
  onContentAppended?: () => void;
  sourceUrl?: string;
  /** Selection-anchored comments (#73): called with the anchor draft
   * when the user asks to comment on the current selection. Providing
   * it enables the selection button + anchor highlights. */
  onRequestCommentAnchor?: (anchor: TextAnchor, highlight?: boolean) => void;
  /** Highlight click: open this thread in the comments panel. */
  onOpenCommentThread?: (threadId: string) => void;
  /** Cited summary (#489): reveal a citation's source passage in the
   * editor, same drift-tolerant resolution as a comment anchor. */
  locateCitationRequest?: { anchor: TextAnchor; nonce: number } | null;
  /** Bump to refetch anchored threads (panel mutations). */
  commentsVersion?: number;
  /** Panel quote click: reveal the anchored passage. */
  locateThreadRequest?: { threadId: string; nonce: number } | null;
  /** Anchored threads whose passage no longer exists in the source. */
  onAnchorOrphansChange?: (orphanThreadIds: string[]) => void;
}

interface AnchoredThread {
  highlight?: boolean;
  threadId: string;
  resolved: boolean;
  anchor: TextAnchor;
}

type ViewMode = 'edit' | 'split' | 'preview';

// Roles that may write a pad (server: PadAction.WRITE = editor and up).
const WRITE_ROLES: ReadonlySet<PadRole> = new Set<PadRole>(['owner', 'admin', 'editor']);

/** Read-only for the signed-in user: an explicit my-role answer below
 * editor (viewer, commenter, no grant = public read), or a public pad
 * not owned by them (public is read-only for non-owners server-side).
 * An unknown/failed answer stays editable: the server still refuses
 * the write, and owners/editors must never lose their editor on a
 * transient my-role error. */
export const isReadOnlyRole = (role: PadRole | null | undefined, sharingPolicy?: string): boolean => {
  if (role === undefined) return false;
  if (role !== 'owner' && sharingPolicy === 'public') return true;
  return role === null || !WRITE_ROLES.has(role);
};

// Overflow-menu entries that write the pad: dropped for a reader.
const READER_HIDDEN_MENU_IDS: ReadonlySet<string> = new Set(['vim', 'snapshot', 'clip', 'sync-block', 'page-block']);

const SAVE_DEBOUNCE_MS = 800;

type CalloutLabels = Record<string, string>;
const CALLOUT_LABELS_FR: CalloutLabels = {
  NOTE: 'Note', TIP: 'Astuce', WARNING: 'Attention', IMPORTANT: 'Important', CAUTION: 'Danger',
};

const CALLOUT_PATTERN = /^((?:>[ \t]?[^\n]*(?:\n|$))+)/gm;

function extractCallouts(text: string, store: string[], labels: CalloutLabels = CALLOUT_LABELS_FR): string {
  return text.replace(CALLOUT_PATTERN, (block) => {
    // GFM: only a marker on the quote's first line makes it a callout.
    const match = block.match(/^>[ \t]*\[!(NOTE|TIP|WARNING|IMPORTANT|CAUTION)\]/i);
    if (!match) return block;
    const type = (match[1] ?? '').toUpperCase();
    const id = store.length;
    const lines = block.trimEnd().split('\n');
    const bodyLines = lines.map((l, i) =>
      i === 0
        ? l.replace(/^>[ \t]*\[!(NOTE|TIP|WARNING|IMPORTANT|CAUTION)\][ \t]*/i, '')
        : l.replace(/^>[ \t]?/, '')
    );
    const body = bodyLines.join('\n').trim();
    const label = labels[type] ?? CALLOUT_LABELS_FR[type];
    if (!label) return block;
    const bodyHtml = wrapTables(sanitizeMarkdownHtml(marked.parse(body, { async: false }) as string));
    store.push(
      `<div class="callout callout--${type.toLowerCase()}">`
      + `<div class="callout__title">${label}</div>`
      + `<div class="callout__body">${bodyHtml}</div></div>`
    );
    // Own paragraph: glued to a text line the token landed inside it
    // and the callout div was restored inside a <p>.
    return `\nCALLOUT_BLOCK_${id}_END\n\n`;
  });
}



// KaTeX is lazy (perf lot 2026-12-19): it is ~76 KB gzip + CSS and
// most documents contain no math, so it loads only when the content
// actually has $...$ / $$...$$ (effect in the component flips
// mathReady, which re-renders the preview). Until then math shows as
// escaped raw TeX, never as unescaped HTML.
type KatexModule = typeof import('katex').default;
let katexModule: KatexModule | null = null;
let katexPromise: Promise<KatexModule> | null = null;
function loadKatex(): Promise<KatexModule> {
  if (katexModule) return Promise.resolve(katexModule);
  if (!katexPromise) {
    katexPromise = Promise.all([
      import('katex'),
      import('katex/dist/katex.min.css'),
    ]).then(([mod]) => {
      katexModule = mod.default;
      return katexModule;
    }).catch((error) => {
      katexPromise = null;
      throw error;
    });
  }
  return katexPromise;
}
function renderMath(tex: string, displayMode: boolean, raw: string): string {
  const cls = displayMode ? 'katex-block' : 'katex-inline';
  // Pending (KaTeX still loading) or failed: the TeX alone, escaped and
  // styled as such, never the raw `$…$` / `$$…$$` delimiters (mobile
  // audit 2026-12-27: they read as a rendering bug). `raw` stays the
  // hover title so the source is still one glance away.
  const pending = (state: string) =>
    `<span class="${cls} ${state}" title="${escapeHtmlText(raw)}">${escapeHtmlText(tex.trim())}</span>`;
  if (!katexModule) return pending('katex-pending');
  // A span (display: block in DocumentPad.scss), never a div: the token
  // is restored wherever marked put it, often inside a <p>, and a div
  // there split the paragraph (empty <p></p>, text left outside it).
  try {
    return `<span class="${cls}">${katexModule.renderToString(tex.trim(), { displayMode, throwOnError: false })}</span>`;
  } catch {
    return pending(`katex-error${displayMode ? ' katex-error--block' : ''}`);
  }
}

/** $$...$$ and $...$ to MATH_* tokens, code left literal. `sources`
 *  keeps the raw TeX per id (heading ids are slugged from it). */
function extractMath(text: string, mathBlocks: string[], sources: string[] = []): string {
  const code = maskCode(text);
  let p = code.text.replace(/\$\$([^\u0000]+?)\$\$/g, (raw, m: string) => {
    const id = mathBlocks.length;
    mathBlocks.push(renderMath(m, true, raw));
    sources.push(raw);
    return `MATH_BLOCK_${id}_END`;
  });
  p = p.replace(/\$([^$\n\u0000]{1,200}?)\$/g, (raw, m: string) => {
    const id = mathBlocks.length;
    mathBlocks.push(renderMath(m, false, raw));
    sources.push(raw);
    return `MATH_INLINE_${id}_END`;
  });
  return code.restore(p);
}

/** `[[name]]` as a link to the resolved pad (red when missing). Built
 *  from escaped text: it is restored after sanitization. */
function wikilinkHtml(name: string, tabs: Tab[], sourceFolder?: string): string {
  const target = resolveWikiLink(name, tabs, sourceFolder);
  const label = escapeHtmlText(parseWikiLink(name).label);
  return target
    ? `<a class="wikilink wikilink--found" data-pad-id="${escapeHtmlText(target.id)}">${label}</a>`
    : `<span class="wikilink wikilink--missing">${label}</span>`;
}

const wikiLabel = (name: string) => parseWikiLink(name).label;

/** Markdown tables in a horizontal scroll box (mobile audit 2026-12-27:
 *  `display: block` on the table itself broke its geometry and cut the
 *  columns on a 390px screen). Applied to sanitized HTML. */
function wrapTables(html: string): string {
  if (!html.includes('<table')) return html;
  return html
    .replace(/<table\b/g, '<div class="table-scroll" tabindex="0"><table')
    .replace(/<\/table>/g, '</table></div>');
}

// Render markdown + KaTeX math (callouts, links; no nested embedding — for transcluded content)
interface SyncBlockLabels {
  badge: string;
  edit: string;
  deleted: string;
  unavailable: string;
  loading: string;
}

const renderInner = (text: string, tabs: Tab[], sourceFolder?: string, calloutLabels?: CalloutLabels, syncLabels?: SyncBlockLabels): string => {
  if (!text) return '';
  // Math before callouts: a formula inside a callout body becomes a
  // token in the callout HTML, restored below.
  const mathBlocks: string[] = [];
  let p = extractMath(text, mathBlocks);
  // Code stays literal; a transclusion inside embedded content is shown
  // as a link (no recursive embedding), never as "!label".
  const links = extractLinks(p, {
    link: name => wikilinkHtml(name, tabs, sourceFolder),
    embed: name => {
      // A sync block inside embedded content is shown as a chip, not
      // expanded again: nesting can therefore never cycle.
      if (syncBlockIdFromName(name)) {
        return {
          html: `<span class="sync-block sync-block--nested">${escapeHtmlText(syncLabels?.badge ?? '')}</span>`,
          block: false,
        };
      }
      return { html: wikilinkHtml(name, tabs, sourceFolder), block: false };
    },
  }, wikiLabel);
  p = links.text;
  const callouts: string[] = [];
  p = extractCallouts(p, callouts, calloutLabels);
  let html = wrapTables(sanitizeMarkdownHtml(marked.parse(p, { async: false }) as string, { ADD_ATTR: ['data-pad-id', 'class', 'id'] }));
  const entries = new Map([...mathPlaceholderEntries(mathBlocks), ...links.entries]);
  html = restorePlaceholders(html, entries);
  html = restorePlaceholders(html, calloutPlaceholderEntries(callouts.map(c => restorePlaceholders(c, entries))));
  return html;
};

// Transclusion targets whose fetch failed (non-2xx or network), with
// the message shown in place of the embed: never an endless "loading".
interface TransclusionFailures { ids: ReadonlySet<string>; label: string; }

const renderContent = (text: string, tabs: Tab[], transcluded: Transcluded = {}, sourceFolder?: string, calloutLabels?: CalloutLabels, failures?: TransclusionFailures, syncBlocks: Record<string, ResolvedSyncBlock> = {}, syncLabels?: SyncBlockLabels): string => {
  if (!text) return '';

  // Block widgets (flashcard decks, habit items, mermaid diagrams)
  // become placeholder tokens that restorePlaceholders swaps back only
  // when marked renders them as a paragraph of their own (#443), read
  // with their container prefix so a widget in a quote, callout or
  // list item stays there; fenced code is masked meanwhile (see
  // lib/documentBlocks).
  const widgets = extractBlockWidgets(text);
  const { mermaid: mermaidDiagrams, decks: flashDecks, habits: habitItems } = widgets;

  // === Block and inline math (before callouts: math in a callout body
  // is restored inside the callout HTML) ===
  const mathBlocks: string[] = [];
  const mathSources: string[] = [];
  let processed = widgets.restoreCode(extractMath(widgets.text, mathBlocks, mathSources));

  // === Transclusions ![[name]] and wikilinks [[name]] (before
  // callouts: a link in a callout body is a token restored in the
  // callout HTML). Code is left literal, labels are escaped, and the
  // embeds are restored after sanitization (see lib/documentLinks).
  const embeds = new Map<string, string>();
  const links = extractLinks(processed, {
    link: name => wikilinkHtml(name, tabs, sourceFolder),
    embed: (name) => {
      const syncId = syncBlockIdFromName(name);
      if (syncId) {
        const resolved = syncBlocks[syncId];
        if (!resolved) {
          return {
            html: `<span class="sync-block sync-block--loading">${escapeHtmlText(syncLabels?.loading ?? '')}</span>`,
            block: false,
          };
        }
        if (resolved.status !== 'ok') {
          const label = resolved.status === 'deleted'
            ? syncLabels?.deleted : syncLabels?.unavailable;
          return {
            html: `<div class="sync-block sync-block--tombstone" role="note">${escapeHtmlText(label ?? '')}</div>`,
            block: true,
          };
        }
        let block = embeds.get(`sync:${syncId}`);
        if (block === undefined) {
          const inner = renderInner(resolved.content ?? '', tabs, sourceFolder, calloutLabels, syncLabels);
          const editButton = resolved.can_write
            ? `<button type="button" class="sync-block__edit" data-sync-edit="${escapeHtmlText(syncId)}">${escapeHtmlText(syncLabels?.edit ?? '')}</button>`
            : '';
          block = `<div class="sync-block"><div class="sync-block__header"><span class="sync-block__badge">${escapeHtmlText(syncLabels?.badge ?? '')}</span><span class="sync-block__title">${escapeHtmlText(resolved.title ?? '')}</span>${editButton}</div><div class="sync-block__body">${inner}</div></div>`;
          embeds.set(`sync:${syncId}`, block);
        }
        return { html: block, block: true };
      }
      const target = resolveWikiLink(name, tabs, sourceFolder);
      const label = escapeHtmlText(parseWikiLink(name).label);
      const transcludedContent = target ? transcluded[target.id] : undefined;
      // Loaded (an empty target pad included) → embed; failed → message;
      // otherwise still loading.
      if (target && transcludedContent !== undefined) {
        let block = embeds.get(target.id);
        if (block === undefined) {
          const tab = tabs.find(candidate => candidate.id === target.id);
          const inner = renderInner(transcludedContent, tabs, tab?.folder, calloutLabels, syncLabels);
          // Title is user-controlled, injected after sanitization: escape it.
          const padId = escapeHtmlText(target.id);
          block = `<div class="transclusion"><div class="transclusion__header"><span class="transclusion__arrow">↗</span><span class="transclusion__title" data-pad-id="${padId}">${escapeHtmlText(tab?.title ?? target.title)}</span></div><div class="transclusion__body">${inner}</div></div>`;
          embeds.set(target.id, block);
        }
        return { html: block, block: true };
      }
      if (target && failures?.ids.has(target.id)) {
        return { html: `<span class="transclusion transclusion--error">↗ ${label} — ${escapeHtmlText(failures.label)}</span>`, block: false };
      }
      if (target) return { html: `<span class="transclusion transclusion--loading">↗ ${label}…</span>`, block: false };
      return { html: `<span class="transclusion transclusion--missing">![[${label}]]</span>`, block: false };
    },
  }, wikiLabel);
  processed = links.text;

  // === Callouts ===
  const callouts: string[] = [];
  processed = extractCallouts(processed, callouts, calloutLabels);

  // Render markdown
  let html = marked.parse(processed, { async: false }) as string;

  // Add heading IDs for TOC, slugged from the math source like the
  // outline (extractToc reads the markdown), not from the token.
  html = addHeadingIds(html, (heading) => linkLabelsIn(heading.replace(
    /MATH_(?:BLOCK|INLINE)_(\d+)_END/g, (token, id: string) => mathSources[Number(id)] ?? token,
  ), links.labels));

  // Sanitize
  html = sanitizeMarkdownHtml(html, {
    ADD_ATTR: ['data-pad-id', 'class', 'id', 'data-diagram', 'data-habit', 'data-done', 'data-deck'],
    FORCE_BODY: false,
  });

  html = wrapTables(html);

  // Restore math, links and embeds in one pass (see
  // lib/previewPlaceholders: the old per-item full-string replaces were
  // O(items x html) and dominated the cost of opening a large document).
  const mathEntries = new Map([...mathPlaceholderEntries(mathBlocks), ...links.entries]);
  html = restorePlaceholders(html, mathEntries);

  // Restore callouts, mermaid placeholders, flashcard decks and
  // habit items in one pass (same single-pass restore as math above).
  // Restored HTML is never rescanned, so widgets and math inside a
  // callout body are restored in the callout HTML first.
  const blockEntries = new Map<string, string>();
  mermaidDiagrams.forEach((diagram, id) => {
    const encoded = btoa(unescape(encodeURIComponent(diagram)));
    blockEntries.set(
      mermaidToken(id),
      `<div class="mermaid-placeholder" data-diagram="${encoded}"></div>`,
    );
  });
  flashDecks.forEach((pairs, id) => {
    const encoded = encodeURIComponent(JSON.stringify(pairs));
    blockEntries.set(deckToken(id), `<div class="flashdeck" data-deck="${encoded}"></div>`);
  });
  habitItems.forEach(({ name, done }, id) => {
    const encoded = encodeURIComponent(name);
    blockEntries.set(
      habitToken(id),
      `<div class="habit-item" data-habit="${encoded}" data-done="${done ? '1' : '0'}"></div>`,
    );
  });
  const innerEntries = new Map([...mathEntries, ...blockEntries]);
  calloutPlaceholderEntries(callouts.map(c => restorePlaceholders(c, innerEntries)))
    .forEach((block, token) => blockEntries.set(token, block));
  html = restorePlaceholders(html, blockEntries);

  return html;
};

const latexDefault = (t: (key: string) => string) => `\\documentclass[12pt,a4paper]{article}
\\usepackage[utf8]{inputenc}
\\usepackage[T1]{fontenc}
\\usepackage{amsmath,amssymb}
\\usepackage{geometry}
\\geometry{margin=2.5cm}

\\title{${t('documentPad.latexDocTitle')}}
\\author{${t('documentPad.latexAuthor')}}
\\date{\\today}

\\begin{document}
\\maketitle

\\section{${t('documentPad.latexIntroSection')}}
${t('documentPad.latexWelcome')}

\\end{document}
`;

const DocumentPad: React.FC<Props> = ({ padId, theme = 'dark', globalThemeDark = true, format = 'markdown', tabs = [], onSelectPad, focusMode = false, onToggleFocus, onPresent, pendingContent, onContentLoaded, onContentChange, contentToAppend, onContentAppended, sourceUrl, onRequestCommentAnchor, onOpenCommentThread, commentsVersion = 0, locateThreadRequest, onAnchorOrphansChange, locateCitationRequest }) => {
  const currentTab = tabs.find(tab => tab.id === padId);
  const sourceFolder = currentTab ? currentTab.folder ?? '' : undefined;
  const isLatex = format === 'latex';
  const { t, i18n } = useTranslation();
  const [content, setContent] = useState('');
  // Preview rendering is O(document) (marked + DOMPurify + KaTeX +
  // innerHTML layout): on a large note it must not run per keystroke
  // or typing itself stalls (fluidity lot 2026-12-20, see
  // lib/previewDelay). The editor and autosave always use the live
  // `content`; only the preview and its derived scans (TOC, word
  // count, transclusions) read this debounced copy. A load or pad
  // switch changes the length by far more than a keystroke, so it
  // syncs immediately and opening a pad never waits on the delay.
  const [previewContent, setPreviewContent] = useState('');
  useEffect(() => {
    const delay = previewDelayMs(content.length);
    if (delay === 0 || Math.abs(content.length - previewContent.length) > 4096) {
      if (previewContent !== content) setPreviewContent(content);
      return;
    }
    const timer = setTimeout(() => setPreviewContent(content), delay);
    return () => clearTimeout(timer);
    // previewContent is read for the jump check only; depending on it
    // would reschedule the timer on every preview sync.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [content]);
  const [mathReady, setMathReady] = useState(() => katexModule !== null);
  // Phone audit (#117): split view halves an already narrow screen into two
  // unreadable columns, so narrow viewports start in preview (reading) and
  // the user can switch to edit/split explicitly.
  const [requestedViewMode, setViewMode] = useState<ViewMode>(() =>
    typeof window !== 'undefined' && window.innerWidth < 640 ? 'preview' : 'split',
  );
  // Effective role on this pad (#63 my-role): a reader (viewer,
  // commenter, public non-owner) gets the reading view only — no
  // edit/split tabs, no editable source, no misleading "Saved" — since
  // the server refuses their write (403). Keyed by pad so a pad switch
  // never inherits the previous pad's answer.
  const [padRole, setPadRole] = useState<{ padId: string; role: PadRole | null } | null>(null);
  const readOnly = isReadOnlyRole(
    padRole?.padId === padId ? padRole.role : undefined,
    currentTab?.sharingPolicy,
  );
  const readOnlyRef = useRef(readOnly);
  readOnlyRef.current = readOnly;
  useEffect(() => {
    let cancelled = false;
    apiV1.myPadRole(padId)
      .then(answer => {
        if (cancelled || !answer || !('role' in answer)) return;
        setPadRole({ padId, role: answer.role });
      })
      .catch(() => { /* unknown role: keep the editor, server enforces */ });
    return () => { cancelled = true; };
  }, [padId]);
  const viewMode: ViewMode = readOnly ? 'preview' : requestedViewMode;
  const [saveStatus, setSaveStatus] = useState<'saved' | 'saving' | 'unsaved' | 'conflict'>('saved');
  const [recoveryDraft, setRecoveryDraft] = useState<LocalDocumentDraft | null>(null);
  const [draftStorageFailed, setDraftStorageFailed] = useState(false);
  const [conflictResolving, setConflictResolving] = useState(false);
  const [conflictResolutionError, setConflictResolutionError] = useState<string | null>(null);
  const contentRef = useRef('');
  const padIdRef = useRef(padId);
  padIdRef.current = padId;
  // Optimistic-concurrency baseline: the pad's updated_at when we last read
  // (or successfully wrote) it. Sent on every save; server rejects with 409
  // if a peer (e.g. the same account on another device) has moved on since.
  const lastUpdatedAt = useRef<string | null>(null);
  // Keep the last server body separate from the in-progress editor text. A
  // rename, tag or folder change advances updated_at without changing this
  // body; a real edit on another device must still be shown as a conflict.
  const persistedContent = useRef('');
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [backlinks, setBacklinks] = useState<Backlink[]>([]);
  const [backlinksFailed, setBacklinksFailed] = useState(false);
  const [linkPage, setLinkPage] = useState<ListPage | null>(null);
  const [loadingLinks, setLoadingLinks] = useState(false);
  const linkGeneration = useRef(0);
  const loadMoreLinks = async () => {
    const generation = linkGeneration.current;
    setLoadingLinks(true);
    setBacklinksFailed(false);
    try {
      const response = await apiFetch(pageUrl(`/api/pad/${padId}/backlinks`, linkPage?.next_cursor));
      if (!response.ok) throw new Error(String(response.status));
      const page: ListPage & { backlinks: Backlink[] } = await response.json();
      if (generation !== linkGeneration.current) return;
      setBacklinks(old => appendUnique(old, page.backlinks, item => item.id));
      setLinkPage(page);
    } catch {
      if (generation === linkGeneration.current) setBacklinksFailed(true);
    } finally {
      if (generation === linkGeneration.current) setLoadingLinks(false);
    }
  };
  // Backlinks keyboard navigation (#33): one Tab stop for the whole
  // list (the last focused backlink, else the first), arrows walk it.
  const [rovingBacklinkId, setRovingBacklinkId] = useState<string | null>(null);
  const backlinkTabStopId = backlinks.some(bl => bl.id === rovingBacklinkId)
    ? rovingBacklinkId
    : backlinks[0]?.id ?? null;
  /* Arrows walk the backlinks (chips wrap in rows, so Left/Right
     count too), Home/End go to the ends, no wrap-around; focus
     only, Enter/Space keep opening the focused pad. Modified
     arrows stay native. */
  const onBacklinksKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (!['ArrowDown', 'ArrowUp', 'ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(event.key)) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const current = (event.target as HTMLElement)
      .closest<HTMLElement>('.document-pad__backlink-item');
    if (!current) return;
    const items = Array.from(
      event.currentTarget.querySelectorAll<HTMLElement>('.document-pad__backlink-item'),
    );
    const at = items.indexOf(current);
    if (at < 0) return;
    const next = event.key === 'Home'
      ? items[0]
      : event.key === 'End'
        ? items.at(-1)
        : items[at + (event.key === 'ArrowDown' || event.key === 'ArrowRight' ? 1 : -1)];
    event.preventDefault();
    next?.focus();
  };
  const { related, notIndexed } = useRelatedPads(padId, 5);
  // Video pads: embedded player + timestamp navigation. `videoMeta` is
  // extracted from a leading HTML comment (see `lib/videoMeta.ts`) so it
  // travels with the markdown and requires no schema change.
  const videoMeta = useMemo(() => readVideoMeta(content), [content]);
  const videoRef = useRef<VideoEmbedHandle | null>(null);
  // Server-persisted video bundle (heavy: transcript segments) — the
  // Regenerate button needs it. Loaded alongside the pad content.
  const [videoBundle, setVideoBundle] = useState<StoredVideoBundle | null>(null);
  const [regenBusy, setRegenBusy] = useState(false);
  const [regenProgress, setRegenProgress] = useState<string | null>(null);
  const [transcluded, setTranscluded] = useState<Transcluded>({});
  // Targets not in `transcluded` yet: fetch in flight, or failed.
  const [transclusionFetch, setTransclusionFetch] = useState<Record<string, 'loading' | 'error'>>({});
  const transclusionFailures = useMemo(() => ({
    ids: new Set(Object.keys(transclusionFetch).filter(id => transclusionFetch[id] === 'error')),
    label: t('documentPad.transclusionFailed'),
  }), [transclusionFetch, t]);
  // Synchronized blocks (#464): resolved server-side with the source
  // pad's own rights; refreshed on focus and every 30 s while the
  // document references at least one, so an edit elsewhere propagates
  // to this display without reopening the pad.
  const [syncBlocks, setSyncBlocks] = useState<Record<string, ResolvedSyncBlock>>({});
  const [syncDialog, setSyncDialog] = useState<{ open: boolean; editId: string | null }>(
    { open: false, editId: null },
  );
  const syncLabels = useMemo<SyncBlockLabels>(() => ({
    badge: t('documentPad.syncBlock'),
    edit: t('documentPad.syncEdit'),
    deleted: t('documentPad.syncDeleted'),
    unavailable: t('documentPad.syncUnavailable'),
    loading: t('documentPad.syncLoading'),
  }), [t]);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [versionRestoring, setVersionRestoring] = useState(false);
  const restoreStartContent = useRef<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [snapshotStatus, setSnapshotStatus] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [tocOpen, setTocOpen] = useState(false);
  const [tocActiveSlug, setTocActiveSlug] = useState<string | null>(null);
  const tocButtonRef = useRef<HTMLButtonElement>(null);
  const tocListRef = useRef<HTMLElement>(null);
  const [habitTick, setHabitTick] = useState(0);
  // LaTeX compile state
  const [latexPdfUrl, setLatexPdfUrl] = useState<string | null>(null);
  const [latexLog, setLatexLog] = useState<string | null>(null);
  const [latexStatus, setLatexStatus] = useState<'idle' | 'compiling' | 'ok' | 'err'>('idle');
  const latexBlobUrl = useRef<string | null>(null);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const saveQueue = useRef<Promise<void>>(Promise.resolve());
  const previewRef = useRef<HTMLDivElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  // Toolbar overflow (anti-slop lot 17): below ~960px of panel width the
  // full action row (~1007px worst case) used to wrap over 2-4 ragged
  // lines. Secondary actions move into a "more" menu instead; primary
  // actions (view switch, listen, flashcards, toc, save status, focus)
  // stay visible. Measured on the pad container, so split panels count,
  // not just the window.
  const [compactToolbar, setCompactToolbar] = useState(false);
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const update = () => {
      const width = el.getBoundingClientRect().width;
      setCompactToolbar(width > 0 && width < 960);
    };
    update();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [loading, loadError]);
  const monacoRef = useRef<monaco.editor.IStandaloneCodeEditor | null>(null);
  const vimStatusRef = useRef<HTMLDivElement>(null);
  const [vimMode, setVimMode] = useState(() => localStorage.getItem('alcove_vim_mode') === '1');
  const [editorNonce, setEditorNonce] = useState(0);

  // ── Selection-anchored comments (#73) ──────────────────────────────
  const anchorsEnabled = !isLatex && onRequestCommentAnchor !== undefined;
  const [anchoredThreads, setAnchoredThreads] = useState<AnchoredThread[]>([]);
  const [selectionDraft, setSelectionDraft] = useState<{
    highlight: TextAnchor | null; anchor: TextAnchor; x: number; y: number; source: 'editor' | 'preview';
  } | null>(null);
  const anchorCallbacksRef = useRef({ onRequestCommentAnchor, onOpenCommentThread });
  anchorCallbacksRef.current = { onRequestCommentAnchor, onOpenCommentThread };

  useEffect(() => {
    if (!anchorsEnabled) { setAnchoredThreads([]); return; }
    let active = true;
    apiFetch(`/api/pad/${padId}/comments`)
      .then(async r => (r.ok ? r.json() : null))
      .then(data => {
        if (!active || !data) return;
        const threads = (data.threads ?? []) as Array<Record<string, unknown>>;
        setAnchoredThreads(threads
          .filter(th => typeof th.anchor_quote === 'string' && th.anchor_quote
            && typeof th.anchor_start === 'number' && typeof th.anchor_end === 'number')
          .map(th => ({
            threadId: String(th.id),
            resolved: th.resolved_at != null,
            anchor: {
              quote: String(th.anchor_quote),
              prefix: String(th.anchor_prefix ?? ''),
              suffix: String(th.anchor_suffix ?? ''),
              start: Number(th.anchor_start),
              end: Number(th.anchor_end),
            },
          })));
      })
      .catch(() => { if (active) setAnchoredThreads([]); });
    return () => { active = false; };
  }, [anchorsEnabled, padId, commentsVersion]);

  const [highlights, setHighlights] = useState<AnchoredThread[]>([]);
  useEffect(() => {
    setHighlights([]);
    if (!anchorsEnabled) return;
    let active = true;
    apiFetch(`/api/pad/${padId}/highlights`)
      .then(async r => r.ok ? r.json() : [])
      .then((rows: Highlight[]) => {
        if (active) setHighlights(rows.map(anchor => ({
          anchor, threadId: anchor.id, highlight: true, resolved: false,
        })));
      })
      .catch(() => { if (active) setHighlights([]); });
    return () => { active = false; };
  }, [anchorsEnabled, padId, commentsVersion]);

  const resolvedAnchors = useMemo<Array<{
    thread: AnchoredThread; resolution: AnchorResolution;
  }>>(
    () => [...anchoredThreads, ...highlights].map(thread => ({
      thread, resolution: (thread.highlight ? locateHighlight : resolveAnchor)(content, thread.anchor),
    })),
    [anchoredThreads, highlights, content],
  );
  const resolvedAnchorsRef = useRef(resolvedAnchors);
  resolvedAnchorsRef.current = resolvedAnchors;

  const orphansKeyRef = useRef('');
  useEffect(() => {
    const orphans = resolvedAnchors
      .filter(({ resolution }) => resolution.status === 'orphan')
      .map(({ thread }) => thread.threadId);
    const key = orphans.join(',');
    if (key !== orphansKeyRef.current) {
      orphansKeyRef.current = key;
      onAnchorOrphansChange?.(orphans);
    }
  }, [resolvedAnchors, onAnchorOrphansChange]);

  useEffect(() => { contentRef.current = content; }, [content]);
  useEffect(() => () => {
    if (saveTimer.current) clearTimeout(saveTimer.current);
  }, [padId]);

  // Attach / detach monaco-vim whenever the toggle flips or the editor remounts.
  useEffect(() => {
    const editor = monacoRef.current;
    if (!editor || isLatex || !vimMode || !vimStatusRef.current) return;
    let vim: { dispose: () => void } | null = null;
    let cancelled = false;
    import('monaco-vim')
      .then(({ initVimMode }) => {
        if (cancelled || !vimStatusRef.current) return;
        try { vim = initVimMode(editor, vimStatusRef.current); } catch { /* noop */ }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
      try { vim?.dispose(); } catch { /* noop */ }
    };
  }, [vimMode, editorNonce, isLatex]);

  const toggleVim = () => setVimMode(v => {
    const next = !v;
    localStorage.setItem('alcove_vim_mode', next ? '1' : '0');
    return next;
  });

  const tocItems = useMemo(() => extractToc(previewContent), [previewContent]);
  const wordCount = useMemo(() => previewContent.trim().split(/\s+/).filter(Boolean).length, [previewContent]);
  const readingTime = Math.ceil(wordCount / 200);
  const flashcardCount = useMemo(() => {
    const m = previewContent.match(/((?:^Q:[ \t]*[^\n]+\n^A:[ \t]*[^\n]+\n?)+)/gm);
    if (!m) return 0;
    return m.reduce((sum, block) => sum + [...block.matchAll(/^Q:/gm)].length, 0);
  }, [previewContent]);

  // Fetch transcluded pads referenced via ![[name]]
  useEffect(() => {
    const targets = findTransclusionTargets(previewContent, tabs, sourceFolder);
    if (targets.length === 0) return;
    targets.forEach(target => {
      if (transcluded[target.id] !== undefined || transclusionFetch[target.id]) return;
      setTransclusionFetch(prev => ({ ...prev, [target.id]: 'loading' }));
      // A refused (403), failed (500) or unreachable target shows an
      // error in the embed instead of loading forever; no automatic
      // retry (reopening the pad tries again).
      apiFetch(`/api/pad/${target.id}`)
        .then(async r => {
          if (!r.ok) throw new Error(`transclusion ${target.id}: ${r.status}`);
          const d = await r.json();
          setTranscluded(prev => ({ ...prev, [target.id]: d?.content || '' }));
          setTransclusionFetch(prev => { const next = { ...prev }; delete next[target.id]; return next; });
        })
        .catch(() => setTransclusionFetch(prev => ({ ...prev, [target.id]: 'error' })));
    });
  }, [previewContent, tabs, sourceFolder]);

  // Resolve synchronized blocks referenced by this document.
  const syncRefsKey = findSyncBlockRefs(previewContent).join(',');
  useEffect(() => {
    const ids = syncRefsKey ? syncRefsKey.split(',') : [];
    if (ids.length === 0) return;
    let cancelled = false;
    const resolve = () => {
      apiFetch('/api/pad/sync-blocks/resolve', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ids: ids.slice(0, 50),
          workspace_id: currentTab?.workspaceId ?? null,
        }),
      })
        .then(async r => {
          if (!r.ok) throw new Error(`sync-blocks resolve: ${r.status}`);
          const data = await r.json();
          if (cancelled) return;
          const next: Record<string, ResolvedSyncBlock> = {};
          for (const block of (data?.blocks ?? []) as ResolvedSyncBlock[]) {
            next[block.id] = block;
          }
          // A failed resolve keeps the previous display; a successful
          // one replaces it whole, so a revoked/deleted source turns
          // into its tombstone instead of showing stale content.
          setSyncBlocks(next);
        })
        .catch(() => {
          if (cancelled) return;
          setSyncBlocks(prev => {
            const next = { ...prev };
            for (const id of ids) {
              if (!next[id]) next[id] = { id, status: 'unavailable' };
            }
            return next;
          });
        });
    };
    resolve();
    const timer = setInterval(() => {
      if (document.visibilityState === 'visible') resolve();
    }, 30_000);
    window.addEventListener('focus', resolve);
    return () => {
      cancelled = true;
      clearInterval(timer);
      window.removeEventListener('focus', resolve);
    };
    // currentTab identity changes with the tab list; its workspace is
    // the only input that matters here.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [syncRefsKey, currentTab?.workspaceId]);

  // Load pad content + backlinks
  useEffect(() => {
    let active = true;
    setLoading(true);
    setSnapshotStatus('idle');
    setLoadError(null);
    setSaveStatus('saved');
    setConflictResolving(false);
    setConflictResolutionError(null);
    setContent('');
    contentRef.current = '';
    persistedContent.current = '';
    linkGeneration.current++;
    setLinkPage(null);
    setLoadingLinks(false);
    setBacklinks([]);
    setBacklinksFailed(false);
    setTranscluded({});
    setTransclusionFetch({});
    setSyncBlocks({});
    setRecoveryDraft(null);
    setDraftStorageFailed(false);
    lastUpdatedAt.current = null;
    Promise.all([
      apiFetch(`/api/pad/${padId}`).then(async r => {
        if (!r.ok) throw new Error(t('documentPad.loadFailedStatus', { status: r.status }));
        return r.json();
      }),
      // A backlinks failure must not block the document, but it is
      // told apart from "no backlinks" (failed: true → message).
      isLatex ? Promise.resolve({ backlinks: [] }) : apiFetch(pageUrl(`/api/pad/${padId}/backlinks`)).then(async r => {
        if (!r.ok) throw new Error(`backlinks: ${r.status}`);
        return r.json();
      }).catch(() => ({ backlinks: [], failed: true })),
    ])
      .then(([padData, blData]) => {
        if (!active) return;
        const loaded = isLatex ? (padData?.data?.source || padData?.content || '') : (padData?.content || '');
        const initial = !loaded && pendingContent ? pendingContent : (loaded || (isLatex ? latexDefault(t) : ''));
        const localDraft = readLocalDocumentDraft(padId);
        if (localDraft && localDraft.content !== initial) setRecoveryDraft(localDraft);
        else {
          setRecoveryDraft(null);
          if (localDraft) clearLocalDocumentDraft(padId, localDraft.content);
        }
        contentRef.current = initial;
        persistedContent.current = loaded;
        setContent(initial);
        lastUpdatedAt.current = padData?.updated_at ?? null;
        if (!loaded && pendingContent) scheduleSave(pendingContent);
        if (!loaded && isLatex && !pendingContent) scheduleSave(latexDefault(t));
        setSaveStatus('saved');
        setLinkPage(blData);
        setBacklinks(blData?.backlinks || []);
        setBacklinksFailed(Boolean((blData as { failed?: boolean } | undefined)?.failed));
        setVideoBundle((padData?.video as StoredVideoBundle | undefined) ?? null);
        // onContentChange only otherwise fires on edits (handleChange) — without this,
        // opening a pad and immediately using an AI action (tags, summary) would send
        // the PREVIOUS pad's stale content, since the parent's copy was never refreshed.
        onContentChange?.(initial);
        onContentLoaded?.();
      })
      .catch(error => {
        if (!active) return;
        console.error(error);
        const localDraft = readLocalDocumentDraft(padId);
        if (localDraft) setRecoveryDraft(localDraft);
        setLoadError(error instanceof Error ? error.message : t('documentPad.loadFailed'));
        onContentLoaded?.();
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [padId, loadAttempt]);

  // Daily note: fill in the "## Hier" AI summary left pending by the backend.
  // The marker embeds yesterday's pad id; we stream a summary from Ollama and
  // swap it in, then persist. Silently removes the marker if Ollama is down.
  const aiSummaryRunning = useRef(false);
  useEffect(() => { aiSummaryRunning.current = false; }, [padId]);
  useEffect(() => {
    const m = content.match(/<!-- ai-summary-pending:([0-9a-f-]{36}) -->/);
    if (!m || aiSummaryRunning.current || loading) return;
    aiSummaryRunning.current = true;
    const marker = m[0];
    const yesterdayId = m[1];
    (async () => {
      try {
        const resp = await apiFetch(`/api/pad/${yesterdayId}`);
        const yContent: string = (await resp.json())?.content || '';
        if (!yContent.trim()) throw new Error('empty');
        const model = localStorage.getItem('pad-ws-ai-model') || 'llama3.2';
        let summary = '';
        const { summarize } = await import('../lib/aiPrompts');
        await summarize(model, yContent, i18n.language.startsWith('fr') ? 'fr' : 'en', (chunk) => { summary += chunk; });
        summary = summary.replace(/<think>[\s\S]*?<\/think>/g, '').trim();
        // #255: the daily-note summary is AI-generated; its marking is
        // written into the note itself so it travels with the content.
        const marked = summary
          ? `${summary}\n\n> ${t('ai.generatedOutput')} · ${model} (Ollama) · ${new Date().toLocaleString(i18n.language, { dateStyle: 'medium', timeStyle: 'short' })}`
          : '';
        setContent(prev => {
          const next = prev.replace(marker, marked);
          scheduleSave(next);
          return next;
        });
      } catch {
        setContent(prev => {
          const next = prev.replace(marker + '\n', '').replace(marker, '');
          scheduleSave(next);
          return next;
        });
      }
    })();
  }, [content, loading]);

  // LaTeX compile function
  const compileLatex = useCallback(async (src: string) => {
    setLatexStatus('compiling');
    try {
      const res = await apiFetch('/api/latex/compile', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source: src }),
      });
      const data = await res.json();
      if (data.success && data.pdf) {
        const bytes = Uint8Array.from(atob(data.pdf), c => c.charCodeAt(0));
        const blob = new Blob([bytes], { type: 'application/pdf' });
        if (latexBlobUrl.current) URL.revokeObjectURL(latexBlobUrl.current);
        const url = URL.createObjectURL(blob);
        latexBlobUrl.current = url;
        setLatexPdfUrl(url);
        setLatexLog(null);
        setLatexStatus('ok');
      } else {
        setLatexLog(data.log ?? t('documentPad.latexUnknownError'));
        setLatexStatus('err');
      }
    } catch {
      setLatexLog(t('documentPad.latexServerUnreachable'));
      setLatexStatus('err');
    }
  }, []);

  // Debounced auto-save
  const scheduleSave = useCallback((text: string) => {
    // A reader cannot write (403): never queue a save nor flag the
    // document "unsaved" for them.
    if (readOnlyRef.current) return;
    setDraftStorageFailed(!writeLocalDocumentDraft(padId, text, lastUpdatedAt.current));
    setSaveStatus('unsaved');
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => {
      saveTimer.current = null;
      void enqueueSerializedSave(saveQueue, async () => {
        if (padIdRef.current === padId) setSaveStatus('saving');
        try {
          const url = isLatex ? `/api/pad/${padId}/data` : `/api/pad/${padId}/doc`;
          const body = isLatex
            ? { data: { source: text }, expected_updated_at: lastUpdatedAt.current }
            : { content: text, format: 'markdown', expected_updated_at: lastUpdatedAt.current };
          let res = await apiFetch(url, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
          });
          if (res.status === 409 && padIdRef.current === padId) {
            const latestResponse = await apiFetch(`/api/pad/${padId}`);
            if (!latestResponse.ok) throw new Error(t('documentPad.rereadFailed', { status: latestResponse.status }));
            const latest = await latestResponse.json();
            const latestContent = isLatex
              ? (latest?.data?.source || latest?.content || '')
              : (latest?.content || '');
            if (latestContent === persistedContent.current && typeof latest?.updated_at === 'string') {
              res = await apiFetch(url, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ...body, expected_updated_at: latest.updated_at }),
              });
            }
          }
          if (res.status === 409) {
            if (padIdRef.current === padId) setSaveStatus('conflict');
            return;
          }
          if (res.ok) {
            const j = await res.json().catch(() => null);
            if (padIdRef.current === padId) persistedContent.current = text;
            if (j?.updated_at) {
              if (padIdRef.current === padId) lastUpdatedAt.current = j.updated_at;
              advanceLocalDocumentDraftVersion(padId, text, j.updated_at);
            }
            clearLocalDocumentDraft(padId, text);
            if (padIdRef.current === padId) {
              if (contentRef.current === text) setSaveStatus('saved');
              else setSaveStatus('unsaved');
            }
          } else if (padIdRef.current === padId) {
            setSaveStatus('unsaved');
          }
        } catch {
          if (padIdRef.current === padId) setSaveStatus('unsaved');
        }
      });
    }, SAVE_DEBOUNCE_MS);
  }, [padId, isLatex]);

  useRetryOnReconnect(
    !readOnly && saveStatus === 'unsaved' && !recoveryDraft && !conflictResolving,
    () => scheduleSave(contentRef.current),
  );

  // The parent mirrors the document text for AI actions; notifying it
  // on every keystroke re-rendered the whole app shell (sidebar
  // included) per character. AI context only needs the settled text,
  // so edits notify after a short pause; load/restore paths still
  // notify immediately through their own onContentChange calls.
  const contentChangeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (contentChangeTimer.current) clearTimeout(contentChangeTimer.current);
  }, []);
  const handleChange = (value: string | undefined) => {
    const text = value ?? '';
    contentRef.current = text;
    setContent(text);
    scheduleSave(text);
    if (contentChangeTimer.current) clearTimeout(contentChangeTimer.current);
    const changePadId = padId;
    contentChangeTimer.current = setTimeout(() => {
      if (padIdRef.current === changePadId) onContentChange?.(contentRef.current);
    }, 300);
  };

  const resolveSaveConflict = async () => {
    if (conflictResolving || saveStatus !== 'conflict') return;
    const conflictPadId = padId;
    const conflictedText = contentRef.current;
    setConflictResolving(true);
    setConflictResolutionError(null);
    try {
      const updatedAt = await saveDocumentAfterConflict(
        conflictPadId,
        isLatex ? `/api/pad/${conflictPadId}/data` : `/api/pad/${conflictPadId}/doc`,
        latestUpdatedAt => isLatex
          ? { data: { source: conflictedText }, expected_updated_at: latestUpdatedAt }
          : { content: conflictedText, format: 'markdown', expected_updated_at: latestUpdatedAt },
      );
      if (padIdRef.current !== conflictPadId) return;
      lastUpdatedAt.current = updatedAt;
      persistedContent.current = conflictedText;
      advanceLocalDocumentDraftVersion(conflictPadId, conflictedText, updatedAt);
      clearLocalDocumentDraft(conflictPadId, conflictedText);
      if (contentRef.current === conflictedText) setSaveStatus('saved');
      else scheduleSave(contentRef.current);
    } catch (cause) {
      if (padIdRef.current === conflictPadId) {
        setConflictResolutionError(cause instanceof Error ? cause.message : t('documentPad.conflictResolveFailed'));
      }
    } finally {
      if (padIdRef.current === conflictPadId) setConflictResolving(false);
    }
  };

  const recoverLocalDraft = () => {
    if (!recoveryDraft) return;
    setLoadError(null);
    lastUpdatedAt.current = recoveryDraft.expectedUpdatedAt;
    contentRef.current = recoveryDraft.content;
    setContent(recoveryDraft.content);
    setRecoveryDraft(null);
    onContentChange?.(recoveryDraft.content);
    scheduleSave(recoveryDraft.content);
  };

  const discardLocalDraft = () => {
    clearLocalDocumentDraft(padId);
    setRecoveryDraft(null);
  };

  /** Re-run /api/ai/video-report using the persisted bundle, then splice the
   * new report body into the current markdown (preserves the user's own
   * `## Notes`, Flashcards, and source-note wikilink). */
  const regenerateReport = useCallback(async () => {
    if (readOnlyRef.current || !videoBundle || !videoBundle.transcript_segments?.length || regenBusy) return;
    setRegenBusy(true);
    setRegenProgress(t('documentPad.regenStarting'));
    try {
      const { videoReport } = await import('../lib/videoReport');
      const model = localStorage.getItem('pad-ws-ai-model') || 'llama3.2';
      let report = '';
      let regenError: string | null = null;
      await videoReport(model, {
        title: videoBundle.author ? `${videoBundle.author}` : '',
        ...(videoBundle.url ? { url: videoBundle.url } : {}),
        author: videoBundle.author ?? '',
        ...(videoBundle.duration != null ? { duration: videoBundle.duration } : {}),
        chapters: videoBundle.chapters ?? [],
        transcript_segments: videoBundle.transcript_segments,
        lang: i18n.language.startsWith('fr') ? 'fr' : 'en',
      }, (e) => {
        if (e.kind === 'progress' && e.msg) setRegenProgress(e.msg);
        else if (e.kind === 'document') report = e.content || '';
        else if (e.kind === 'error') regenError = e.error || 'regen failed';
      });
      if (readOnlyRef.current || padIdRef.current !== padId) return;
      if (regenError && !report) throw new Error(regenError);
      if (!report) throw new Error(t('documentPad.regenEmptyReport'));
      // Splice: keep the video-meta comment + header + user's ## Notes block.
      setContent(prev => {
        const next = replaceReportBody(prev, report);
        scheduleSave(next);
        onContentChange?.(next);
        return next;
      });
    } catch (e) {
      setRegenProgress(t('documentPad.regenErrorConsole'));
      console.error('[alcove] regenerate report failed:', e);
    } finally {
      setRegenBusy(false);
      // Clear the progress line after a beat so the button label reverts.
      setTimeout(() => setRegenProgress(null), 1500);
    }
  }, [padId, videoBundle, regenBusy, scheduleSave, onContentChange]);

  // Insert a sync-block reference at the cursor (or append it when
  // the editor is not mounted, e.g. preview-only reading).
  const [pageTag, setPageTag] = useState<string | null>(null);
  const tag = (pageTag ?? '').trim().replace(/^#/, '').trim();
  const insertBlock = useCallback((syntax: string) => {
    const editor = monacoRef.current;
    const pos = editor?.getPosition();
    if (editor && pos) {
      editor.executeEdits('sync-block-insert', [{
        range: {
          startLineNumber: pos.lineNumber, startColumn: pos.column,
          endLineNumber: pos.lineNumber, endColumn: pos.column,
        },
        text: `\n\n${syntax}\n\n`,
      }]);
      editor.focus();
      return;
    }
    setContent(prev => {
      const next = `${prev}${prev.trim() ? '\n\n' : ''}${syntax}\n`;
      contentRef.current = next;
      scheduleSave(next);
      return next;
    });
  }, [scheduleSave]);

  // Web clipper: fetch a URL server-side and append its content as Markdown
  const [clipping, setClipping] = useState(false);
  const [clipOpen, setClipOpen] = useState(false);
  const [clipValue, setClipValue] = useState('');
  const [templateOpen, setTemplateOpen] = useState(false);
  const [templateName, setTemplateName] = useState('');
  const confirm = useConfirm();
  const { toast } = useToast();
  // Saving a personal template under an existing name replaces its
  // content: never do that silently, ask first (cancel keeps both the
  // old template and this dialog open so the name can be changed).
  const saveTemplate = async () => {
    const name = templateName.trim();
    if (!name) return;
    if (findUserTemplate(name)) {
      const confirmed = await confirm({
        title: t('documentPad.templateOverwriteTitle', { name }),
        message: t('documentPad.templateOverwriteMessage'),
        confirmLabel: t('documentPad.templateOverwrite'),
        danger: true,
      });
      if (!confirmed) return;
    }
    saveUserTemplate({ icon: '', title: name, content });
    setTemplateName('');
    setTemplateOpen(false);
    toast({ message: t('documentPad.templateSaved', { name }), tone: 'success' });
  };
  const clipUrl = useCallback(async (url: string) => {
    if (!url?.trim()) return;
    setClipping(true);
    try {
      const resp = await apiFetch('/api/ai/clip', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: url.trim() }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data?.detail || 'clip failed');
      const block = `\n\n## ${data.title}\n\n> ${t('documentPad.clipSourceLabel')} : ${data.url}\n\n${data.markdown}\n`;
      setContent(prev => {
        const next = prev + block;
        scheduleSave(next);
        return next;
      });
    } catch (e) {
      setExportError(t('editor.clipFailed') + (e instanceof Error ? ` ${e.message}` : ''));
    } finally {
      setClipping(false);
    }
  }, [t, scheduleSave]);

  // Append AI-generated content to the editor
  useEffect(() => {
    if (versionRestoring || !contentToAppend || !monacoRef.current) return;
    const editor = monacoRef.current;
    const model = editor.getModel();
    if (!model) return;
    const lineCount = model.getLineCount();
    const lastCol = model.getLineLength(lineCount) + 1;
    const separator = content.trim() ? '\n\n' : '';
    const insertion = `${separator}${contentToAppend}`;
    editor.executeEdits('ai-insert', [{
      range: { startLineNumber: lineCount, startColumn: lastCol, endLineNumber: lineCount, endColumn: lastCol },
      text: insertion,
    }]);
    onContentAppended?.();
  }, [contentToAppend, versionRestoring]); // eslint-disable-line react-hooks/exhaustive-deps

  // Handle wikilink clicks in preview
  useEffect(() => {
    const el = previewRef.current;
    if (!el) return;
    const handler = (e: MouseEvent) => {
      const edit = (e.target as HTMLElement).closest('[data-sync-edit]');
      if (edit) {
        e.preventDefault();
        setSyncDialog({ open: true, editId: edit.getAttribute('data-sync-edit') });
        return;
      }
      const target = (e.target as HTMLElement).closest('[data-pad-id]');
      if (target) {
        e.preventDefault();
        const id = target.getAttribute('data-pad-id');
        if (id && onSelectPad) onSelectPad(id);
      }
    };
    el.addEventListener('click', handler);
    return () => el.removeEventListener('click', handler);
  }, [onSelectPad, viewMode]);

  // Image paste — intercept before Monaco, with optional OCR
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const handler = async (e: ClipboardEvent) => {
      const items = Array.from(e.clipboardData?.items || []);
      const imageItem = items.find(i => i.type.startsWith('image/'));
      if (!imageItem || !monacoRef.current || viewMode === 'preview') return;
      e.preventDefault();
      e.stopPropagation();
      const file = imageItem.getAsFile();
      if (!file) return;
      const reader = new FileReader();
      reader.onload = async (evt) => {
        const dataUrl = evt.target?.result as string;
        const editor = monacoRef.current;
        if (!editor) return;
        const pos = editor.getPosition();
        if (!pos) return;

        // Insert image placeholder immediately
        const insertText = (text: string) => {
          const currentPos = editor.getPosition() || pos;
          editor.executeEdits('paste-image', [{
            range: { startLineNumber: currentPos.lineNumber, startColumn: currentPos.column, endLineNumber: currentPos.lineNumber, endColumn: currentPos.column },
            text,
          }]);
        };
        insertText(`![image](${dataUrl})\n`);

        // OCR in background
        try {
          const { createWorker } = await import('tesseract.js');
          const worker = await createWorker('fra+eng');
          const { data: { text } } = await worker.recognize(dataUrl);
          await worker.terminate();
          const trimmed = text.trim();
          if (trimmed.length > 10) {
            const ocrBlock = `\n> **OCR :** ${trimmed.replace(/\n+/g, ' ')}\n`;
            insertText(ocrBlock);
          }
        } catch {
          // OCR failed silently
        }
      };
      reader.readAsDataURL(file);
    };
    container.addEventListener('paste', handler as unknown as EventListener, true);
    return () => container.removeEventListener('paste', handler as unknown as EventListener, true);
  }, [viewMode]);

  const scrollToHeading = (slug: string) => {
    const el = previewRef.current?.querySelector(`#toc-${slug}`) as HTMLElement | null;
    el?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    setTocActiveSlug(slug);
    if (window.innerWidth <= 640) setTocOpen(false);
  };

  const closeToc = useCallback(() => {
    setTocOpen(false);
    tocButtonRef.current?.focus();
  }, []);

  // Section active au scroll, seulement panneau ouvert (rAF, borné aux titres).
  useEffect(() => {
    if (!tocOpen) return;
    const preview = previewRef.current;
    if (!preview) return;
    let raf = 0;
    const update = () => {
      raf = 0;
      const top = preview.getBoundingClientRect().top;
      let current: string | null = null;
      preview.querySelectorAll('h1[id^="toc-"], h2[id^="toc-"], h3[id^="toc-"]').forEach(h => {
        if (h.getBoundingClientRect().top - top <= Math.min(240, preview.clientHeight / 3)) current = h.id.slice(4);
      });
      setTocActiveSlug(prev => (prev === current ? prev : current));
    };
    const onScroll = () => { if (!raf) raf = requestAnimationFrame(update); };
    update();
    preview.addEventListener('scroll', onScroll, { passive: true });
    return () => { preview.removeEventListener('scroll', onScroll); if (raf) cancelAnimationFrame(raf); };
  }, [tocOpen, tocItems]);

  const onTocKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === 'Escape') { event.preventDefault(); closeToc(); return; }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    const items = Array.from(tocListRef.current?.querySelectorAll<HTMLButtonElement>('.document-pad__toc-item') ?? []);
    const at = items.indexOf(document.activeElement as HTMLButtonElement);
    if (at < 0) return;
    event.preventDefault();
    const next = event.key === 'Home' ? items[0]
      : event.key === 'End' ? items.at(-1)
      : items[at + (event.key === 'ArrowDown' ? 1 : -1)];
    next?.focus();
  };

  // Strip the video meta comment before render so its JSON payload never
  // shows up in the preview (browsers hide HTML comments, but marked can
  // occasionally break them across paragraphs during transclusion).
  // Lazy KaTeX: fetch it only when this document (or a transclusion
  // target already loaded) contains math, then re-render the preview.
  useEffect(() => {
    const hasMath = previewContent.includes('$')
      || Object.values(transcluded).some(text => text.includes('$'))
      || Object.values(syncBlocks).some(block => (block.content ?? '').includes('$'));
    if (mathReady || !hasMath) return;
    let cancelled = false;
    loadKatex()
      .then(() => { if (!cancelled) setMathReady(true); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [previewContent, transcluded, syncBlocks, mathReady]);

  // Memoized: renderContent runs marked + sanitization over the whole
  // document; unrelated state changes must not redo it. Edit-only mode
  // shows no preview, so it computes nothing (exportPdf renders fresh
  // on demand); split/preview render the debounced previewContent.
  const renderedHtml = useMemo(() => viewMode === 'edit' ? '' : renderContent(
    videoMeta ? stripVideoMeta(previewContent) : previewContent,
    tabs, transcluded, sourceFolder,
    {
      NOTE: t('documentPad.calloutNote'), TIP: t('documentPad.calloutTip'),
      WARNING: t('documentPad.calloutWarning'), IMPORTANT: t('documentPad.calloutImportant'),
      CAUTION: t('documentPad.calloutCaution'),
    },
    transclusionFailures, syncBlocks, syncLabels,
    // mathReady: re-render once KaTeX lands (renderContent reads the
    // module cache filled by loadKatex).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  ), [previewContent, viewMode, tabs, transcluded, transclusionFailures, syncBlocks, syncLabels, sourceFolder, t, videoMeta, mathReady]);
  const monacoTheme = (theme === 'light' || !globalThemeDark) ? 'light' : 'vs-dark';

  // ── Anchor highlights: Monaco decorations (source) ─────────────────
  const decorationsRef = useRef<{
    editor: monaco.editor.IStandaloneCodeEditor;
    collection: monaco.editor.IEditorDecorationsCollection;
  } | null>(null);
  useEffect(() => {
    const editor = monacoRef.current;
    if (!editor || isLatex) return;
    const model = editor.getModel();
    if (!model) return;
    if (decorationsRef.current?.editor !== editor) {
      decorationsRef.current = { editor, collection: editor.createDecorationsCollection() };
    }
    const decorations = resolvedAnchors
      .filter(({ thread, resolution }) => !thread.resolved && resolution.status !== 'orphan')
      .map(({ thread, resolution }) => {
        const range = resolution as { start: number; end: number };
        const startPos = model.getPositionAt(Math.min(range.start, model.getValueLength()));
        const endPos = model.getPositionAt(Math.min(range.end, model.getValueLength()));
        return {
          range: {
            startLineNumber: startPos.lineNumber, startColumn: startPos.column,
            endLineNumber: endPos.lineNumber, endColumn: endPos.column,
          },
          options: {
            className: 'alcove-comment-anchor-editor',
            hoverMessage: {
              value: `« ${plainQuote(thread.anchor.quote).replace(/[\[\]()]/g, '')} »`,
            },
          },
        };
      });
    decorationsRef.current.collection.set(decorations);
  }, [resolvedAnchors, editorNonce, viewMode, isLatex]);

  // ── Anchor highlights: <mark> in the rendered preview ──────────────
  // Single-text-node matches only: a quote spanning several rendered
  // blocks keeps its panel thread but gets no partial fake highlight.
  useEffect(() => {
    const el = previewRef.current;
    if (!el || isLatex) return;
    el.querySelectorAll('mark.alcove-comment-anchor').forEach(mark => {
      mark.replaceWith(...Array.from(mark.childNodes));
    });
    el.normalize();
    const renderedText = highlights.length ? el.textContent ?? '' : '';
    for (const { thread, resolution } of resolvedAnchors) {
      if (thread.resolved || resolution.status === 'orphan') continue;
      const needle = thread.highlight ? thread.anchor.quote : plainQuote(thread.anchor.quote);
      // Render only literal, unique single-node passages. Markdown can
      // collapse distinct source spans to identical rendered words.
      if (thread.highlight && (!previewHighlight(content, needle)
        || !previewHighlight(renderedText, needle))) continue;
      if (!needle) continue;
      const pattern = new RegExp(
        (thread.highlight ? [needle] : needle.split(' ')).map(word => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+'),
      );
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, {
        acceptNode: (node) => {
          let p: Node | null = node.parentNode;
          while (p && p !== el) {
            const tag = (p as HTMLElement).tagName;
            if (tag === 'CODE' || tag === 'PRE' || tag === 'MARK') {
              return NodeFilter.FILTER_REJECT;
            }
            p = p.parentNode;
          }
          return pattern.test(node.nodeValue || '')
            ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
        },
      });
      const textNode = walker.nextNode() as Text | null;
      if (!textNode) continue;
      const match = pattern.exec(textNode.nodeValue || '');
      if (!match) continue;
      const range = document.createRange();
      range.setStart(textNode, match.index);
      range.setEnd(textNode, match.index + match[0].length);
      const mark = document.createElement('mark');
      mark.className = 'alcove-comment-anchor';
      mark.dataset.threadId = thread.threadId;
      if (thread.highlight) mark.dataset.highlight = 'true';
      mark.tabIndex = 0;
      mark.setAttribute('role', 'button');
      mark.setAttribute('aria-label', t('comments.anchorLocate'));
      try {
        range.surroundContents(mark);
      } catch { /* range crosses node boundaries: leave unhighlighted */ }
    }
    const openFromMark = (target: EventTarget | null) => {
      const mark = (target as HTMLElement | null)?.closest?.(
        'mark.alcove-comment-anchor',
      ) as HTMLElement | null;
      if (mark?.dataset.threadId) {
        anchorCallbacksRef.current.onOpenCommentThread?.((mark.dataset.highlight ? 'highlight:' : '') + mark.dataset.threadId);
        return true;
      }
      return false;
    };
    const onClick = (e: MouseEvent) => { openFromMark(e.target); };
    const onKey = (e: KeyboardEvent) => {
      if ((e.key === 'Enter' || e.key === ' ') && openFromMark(e.target)) {
        e.preventDefault();
      }
    };
    el.addEventListener('click', onClick);
    el.addEventListener('keydown', onKey);
    return () => {
      el.removeEventListener('click', onClick);
      el.removeEventListener('keydown', onKey);
    };
  }, [renderedHtml, resolvedAnchors, viewMode, isLatex, t, content, highlights]);

  // ── Selection in the rendered preview -> comment button ────────────
  useEffect(() => {
    if (!anchorsEnabled) return;
    const onSelection = () => {
      const sel = window.getSelection();
      const el = previewRef.current;
      if (!sel || sel.isCollapsed || !el || !sel.anchorNode
        || !el.contains(sel.anchorNode)) {
        setSelectionDraft(prev => (prev?.source === 'preview' ? null : prev));
        return;
      }
      const anchor = anchorFromPreviewSelection(contentRef.current, sel.toString());
      if (!anchor) {
        setSelectionDraft(prev => (prev?.source === 'preview' ? null : prev));
        return;
      }
      const rect = sel.getRangeAt(0).getBoundingClientRect();
      setSelectionDraft({
        anchor,
        highlight: previewHighlight(el.textContent ?? '', sel.toString())
          && previewHighlight(contentRef.current, sel.toString()),
        x: Math.max(8, Math.min(rect.left, window.innerWidth - 230)),
        y: Math.max(8, rect.top - 62),
        source: 'preview',
      });
    };
    document.addEventListener('selectionchange', onSelection);
    return () => document.removeEventListener('selectionchange', onSelection);
  }, [anchorsEnabled]);

  // The floating button is positioned in viewport coordinates: any
  // scroll inside the pad detaches it from the selection, so drop it.
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const clear = () => setSelectionDraft(null);
    container.addEventListener('scroll', clear, true);
    return () => container.removeEventListener('scroll', clear, true);
  }, []);

  // ── Panel quote click -> reveal the passage ────────────────────────
  const lastLocateNonceRef = useRef(0);
  useEffect(() => {
    if (!locateThreadRequest
      || locateThreadRequest.nonce === lastLocateNonceRef.current) return;
    lastLocateNonceRef.current = locateThreadRequest.nonce;
    const found = resolvedAnchorsRef.current.find(
      ({ thread }) => thread.threadId === locateThreadRequest.threadId,
    );
    if (!found || found.resolution.status === 'orphan') return;
    const mark = previewRef.current?.querySelector(
      `mark.alcove-comment-anchor[data-thread-id="${locateThreadRequest.threadId}"]`,
    ) as HTMLElement | null;
    if (mark && viewMode !== 'edit') {
      mark.scrollIntoView({ block: 'center', behavior: 'smooth' });
      mark.classList.add('alcove-comment-anchor--flash');
      setTimeout(() => mark.classList.remove('alcove-comment-anchor--flash'), 1600);
      return;
    }
    const editor = monacoRef.current;
    const model = editor?.getModel();
    if (editor && model) {
      const range = found.resolution as { start: number; end: number };
      const startPos = model.getPositionAt(range.start);
      const endPos = model.getPositionAt(range.end);
      const monacoRange = {
        startLineNumber: startPos.lineNumber, startColumn: startPos.column,
        endLineNumber: endPos.lineNumber, endColumn: endPos.column,
      };
      editor.revealRangeInCenter(monacoRange);
      editor.setSelection(monacoRange);
      editor.focus();
    }
  }, [locateThreadRequest, viewMode]);

  // ── Cited summary panel citation click -> reveal the passage (#489) ──
  // Same drift-tolerant resolution as comment anchors (resolveAnchor):
  // "orphan" (document edited since generation) is reported as such,
  // never a highlight faked onto unrelated text. No mark to prefer
  // here (citations aren't rendered inline), so this always goes
  // straight to Monaco; a no-op when it isn't mounted in this view mode.
  const lastCitationNonceRef = useRef(0);
  useEffect(() => {
    if (!locateCitationRequest
      || locateCitationRequest.nonce === lastCitationNonceRef.current) return;
    lastCitationNonceRef.current = locateCitationRequest.nonce;
    const resolution = resolveAnchor(content, locateCitationRequest.anchor);
    if (resolution.status === 'orphan') return;
    const editor = monacoRef.current;
    const model = editor?.getModel();
    if (!editor || !model) return;
    const startPos = model.getPositionAt(resolution.start);
    const endPos = model.getPositionAt(resolution.end);
    const monacoRange = {
      startLineNumber: startPos.lineNumber, startColumn: startPos.column,
      endLineNumber: endPos.lineNumber, endColumn: endPos.column,
    };
    editor.revealRangeInCenter(monacoRange);
    editor.setSelection(monacoRange);
    editor.focus();
  }, [locateCitationRequest, content]);

  // Wire `[MM:SS]` / `[H:MM:SS]` timestamps in the rendered preview to seek
  // the embedded video. We walk the DOM text nodes (not innerHTML.replace)
  // so we don't destroy any surrounding link/code/emphasis markup. Only
  // active when the pad actually has a video attached.
  useEffect(() => {
    const el = previewRef.current;
    if (!el || !videoMeta) return;
    const TS_RE = /\[((?:\d{1,2}:)?\d{1,2}:\d{2})\]/g;

    // Collect text nodes upfront — mutating during traversal would skip nodes.
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, {
      acceptNode: (node) => {
        // Skip inside code blocks + existing timestamp buttons.
        let p: Node | null = node.parentNode;
        while (p && p !== el) {
          const tag = (p as HTMLElement).tagName;
          if (tag === 'CODE' || tag === 'PRE' || (p as HTMLElement).classList?.contains?.('video-timestamp')) {
            return NodeFilter.FILTER_REJECT;
          }
          p = p.parentNode;
        }
        return TS_RE.test(node.nodeValue || '') ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
      },
    });

    const targets: Text[] = [];
    let n: Node | null;
    while ((n = walker.nextNode())) targets.push(n as Text);

    for (const textNode of targets) {
      const text = textNode.nodeValue || '';
      TS_RE.lastIndex = 0;
      const frag = document.createDocumentFragment();
      let last = 0;
      for (const m of text.matchAll(TS_RE)) {
        const idx = m.index ?? 0;
        if (idx > last) frag.appendChild(document.createTextNode(text.slice(last, idx)));
        const seconds = parseTimestamp(m[1] ?? '');
        if (seconds == null) {
          frag.appendChild(document.createTextNode(m[0]));
        } else {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'video-timestamp';
          btn.dataset.seek = String(seconds);
          btn.textContent = m[1] ?? '';
          btn.title = t('documentPad.jumpTo', { time: m[1] ?? '' });
          frag.appendChild(btn);
        }
        last = idx + m[0].length;
      }
      if (last < text.length) frag.appendChild(document.createTextNode(text.slice(last)));
      textNode.parentNode?.replaceChild(frag, textNode);
    }

    // Delegated click handler — one listener per preview render.
    const onClick = (e: MouseEvent) => {
      const btn = (e.target as HTMLElement | null)?.closest?.('button.video-timestamp') as HTMLButtonElement | null;
      if (!btn) return;
      e.preventDefault();
      const s = parseInt(btn.dataset.seek || '0', 10);
      if (Number.isFinite(s)) videoRef.current?.seekTo(s);
    };
    el.addEventListener('click', onClick);
    return () => el.removeEventListener('click', onClick);
  }, [renderedHtml, videoMeta]);

  // Render mermaid diagrams after preview updates
  useEffect(() => {
    const el = previewRef.current;
    if (!el) return;
    // Every diagram, rendered ones included: a theme switch keeps the
    // preview HTML (no new placeholders) but must recolour the diagrams.
    const placeholders = el.querySelectorAll<HTMLElement>('.mermaid-placeholder');
    if (placeholders.length === 0) return;
    // Lazy mermaid (perf lot 2026-12-19): ~140 KB gzip core that only
    // documents with ```mermaid fences need.
    let cancelled = false;
    void import('mermaid').then(({ default: mermaid }) => {
      if (cancelled) return;
      // Same rule as the editor (monacoTheme): the pad theme is dark by
      // default, so following it alone drew black boxes on a light UI
      // (mobile audit 2026-12-27). 'strict' encodes HTML in labels and
      // disables click handlers; the SVG is sanitized on top of that.
      mermaid.initialize({
        startOnLoad: false,
        securityLevel: 'strict',
        theme: 'base',
        themeVariables: mermaidThemeVariables(theme !== 'light' && globalThemeDark),
      });
      placeholders.forEach(async (node, idx) => {
      const encoded = node.getAttribute('data-diagram') || '';
      if (!encoded) return;
      try {
        const diagram = decodeURIComponent(escape(atob(encoded)));
        const id = `mermaid-${Date.now()}-${idx}`;
        const { svg } = await mermaid.render(id, diagram);
        if (cancelled) return;
        node.innerHTML = sanitizeMermaidSvg(svg);
        // Natural width, read by the phone CSS: the diagram scrolls
        // sideways in its box instead of shrinking to unreadable text.
        const naturalWidth = node.querySelector('svg')?.style.maxWidth;
        if (naturalWidth) node.style.setProperty('--mermaid-natural-width', naturalWidth);
        node.classList.add('mermaid-rendered');
      } catch (e) {
        node.innerHTML = `<pre class="mermaid-error">${escapeHtmlText(e instanceof Error ? e.message : String(e))}</pre>`;
      }
      });
    }).catch(() => undefined);
    return () => { cancelled = true; };
  }, [renderedHtml, theme, globalThemeDark]);

  // Render habit tracker widgets after preview HTML changes
  useEffect(() => {
    const el = previewRef.current;
    if (!el) return;
    const items = el.querySelectorAll<HTMLElement>('.habit-item[data-habit]');
    if (items.length === 0) return;

    const todayStr = new Date().toISOString().slice(0, 10);
    const last7 = Array.from({ length: 7 }, (_, i) => {
      const d = new Date();
      d.setDate(d.getDate() - (6 - i));
      return d.toISOString().slice(0, 10);
    });

    items.forEach(node => {
      const name = decodeURIComponent(node.getAttribute('data-habit') || '');
      const lsKey = (date: string) => `habit-${padId}-${name}-${date}`;
      const todayDone = localStorage.getItem(lsKey(todayStr)) === '1';

      const dots = last7.map(d => {
        const done = localStorage.getItem(lsKey(d)) === '1';
        const isToday = d === todayStr;
        return `<div class="habit-tracker__dot${done ? ' habit-tracker__dot--done' : ''}${isToday ? ' habit-tracker__dot--today' : ''}" title="${d}"></div>`;
      }).join('');

      // One .habit-tracker box (label + 7 days): without this wrapper
      // the box/flex CSS never applied and the checkbox and dots sat
      // loose under the label (mobile audit 2026-12-27).
      node.innerHTML = `<div class="habit-tracker">
        <label class="habit-tracker__label">
          <input class="habit-tracker__check" type="checkbox" ${todayDone ? 'checked' : ''} data-habit-name="${encodeURIComponent(name)}" data-habit-date="${todayStr}" />
          <span class="habit-tracker__name">${escapeHtmlText(name)}</span>
        </label>
        <div class="habit-tracker__grid">${dots}</div>
      </div>`;

      node.querySelector<HTMLInputElement>('.habit-tracker__check')?.addEventListener('change', (e) => {
        const input = e.target as HTMLInputElement;
        const hName = decodeURIComponent(input.getAttribute('data-habit-name') || '');
        const hDate = input.getAttribute('data-habit-date') || '';
        localStorage.setItem(`habit-${padId}-${hName}-${hDate}`, input.checked ? '1' : '0');
        setHabitTick(t => t + 1);
      });
    });
  }, [renderedHtml, padId, habitTick]);

  // Render flashcard decks after preview HTML changes
  useEffect(() => {
    const el = previewRef.current;
    if (!el) return;
    const decks = el.querySelectorAll<HTMLElement>('.flashdeck[data-deck]:not(.flashdeck--rendered)');
    decks.forEach(node => {
      node.classList.add('flashdeck--rendered');
      let pairs: { q: string; a: string }[] = [];
      try { pairs = JSON.parse(decodeURIComponent(node.getAttribute('data-deck') || '[]')); } catch { return; }
      if (!pairs.length) return;

      // SM-2 helpers
      const SM2_KEY = `sm2-${padId}-${node.getAttribute('data-deck')?.slice(0, 16)}`;
      interface SM2Card { n: number; ef: number; interval: number; due: number }
      const loadSM2 = (): SM2Card[] => {
        try { return JSON.parse(localStorage.getItem(SM2_KEY) || '[]'); } catch { return []; }
      };
      const saveSM2 = (cards: SM2Card[]) => localStorage.setItem(SM2_KEY, JSON.stringify(cards));
      const today = () => Math.floor(Date.now() / 86400000);

      let sm2 = loadSM2();
      if (sm2.length !== pairs.length) {
        sm2 = pairs.map(() => ({ n: 0, ef: 2.5, interval: 1, due: today() }));
        saveSM2(sm2);
      }

      const updateSM2 = (idx: number, quality: number /* 0-5 */) => {
        const c = sm2[idx];
        if (!c) return;
        const ef = Math.max(1.3, c.ef + 0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02));
        let interval = c.n === 0 ? 1 : c.n === 1 ? 6 : Math.round(c.interval * ef);
        sm2[idx] = { n: c.n + 1, ef, interval, due: today() + interval };
        saveSM2(sm2);
      };

      const dueToday = () => sm2.filter(c => c.due <= today()).length;

      let current = 0;
      let flipped = false;
      let score = { ok: 0, ko: 0 };

      const render = () => {
        const pair = pairs[current];
        const card = sm2[current];
        if (!pair || !card) return;
        const { q, a } = pair;
        const total = pairs.length;
        const isDue = card.due <= today();
        const dueCount = dueToday();
        node.innerHTML = `
          <div class="flashdeck__widget">
            <div class="flashdeck__header">
              <span class="flashdeck__counter">${current + 1} / ${total}</span>
              <span class="flashdeck__score">✓ ${score.ok} · ✕ ${score.ko}</span>
              ${dueCount > 0 ? `<span class="flashdeck__due">${t('documentPad.flashDue', { count: dueCount })}</span>` : ''}
            </div>
            ${!isDue && card.n > 0 ? `<div class="flashdeck__next-due">${t('documentPad.flashNextDue', { count: card.due - today() })}</div>` : ''}
            <div class="flashdeck__card${flipped ? ' flashdeck__card--flipped' : ''}">
              <div class="flashdeck__front"><span class="flashdeck__label">Q</span><div class="flashdeck__text">${escapeHtmlText(q)}</div></div>
              <div class="flashdeck__back"><span class="flashdeck__label">A</span><div class="flashdeck__text">${escapeHtmlText(a)}</div></div>
            </div>
            ${flipped ? `
              <div class="flashdeck__actions">
                <button class="flashdeck__btn flashdeck__btn--ko" data-r="ko">✕ ${t('documentPad.flashHard')}</button>
                <button class="flashdeck__btn flashdeck__btn--ok" data-r="ok">✓ ${t('documentPad.flashEasy')}</button>
              </div>` : `
              <button class="flashdeck__flip">${t('documentPad.flashReveal')}</button>
            `}
          </div>`;

        node.querySelector('.flashdeck__card')?.addEventListener('click', () => { flipped = !flipped; render(); });
        node.querySelector('.flashdeck__flip')?.addEventListener('click', () => { flipped = true; render(); });
        node.querySelectorAll<HTMLElement>('[data-r]').forEach(btn => {
          btn.addEventListener('click', () => {
            const isOk = btn.dataset.r === 'ok';
            if (isOk) score.ok++; else score.ko++;
            updateSM2(current, isOk ? 5 : 2);
            current = (current + 1) % total;
            flipped = false;
            render();
          });
        });
      };

      render();
    });
  }, [renderedHtml, padId, t]);

  const exportMarkdown = () => {
    setExportError(null);
    try {
      downloadMarkdown(contentRef.current, tabs.find(tab => tab.id === padId)?.title || 'document');
    } catch {
      setExportError(t('documentPad.exportMdFailed'));
    }
  };

  const exportPdf = () => {
    setExportError(null);
    // Fresh render from the live text: the on-screen preview may be
    // debounced behind the last keystrokes, or not computed at all
    // in edit-only mode.
    const exportHtml = renderContent(
      videoMeta ? stripVideoMeta(contentRef.current) : contentRef.current,
      tabs, transcluded, sourceFolder,
      {
        NOTE: t('documentPad.calloutNote'), TIP: t('documentPad.calloutTip'),
        WARNING: t('documentPad.calloutWarning'), IMPORTANT: t('documentPad.calloutImportant'),
        CAUTION: t('documentPad.calloutCaution'),
      },
      transclusionFailures, syncBlocks, syncLabels,
    );
    const tab = tabs.find(tab => tab.id === padId);
    const title = tab?.title || 'Document';
    const safeTitle = escapeHtmlText(title);
    const dateStr = new Date().toLocaleDateString(i18n.language, { day: 'numeric', month: 'long', year: 'numeric' });
    let win: Window | null = null;
    try {
      win = window.open('', '_blank');
      if (!win) {
        setExportError(t('documentPad.exportPdfBlocked'));
        return;
      }
      win.opener = null;
      win.document.write(`<!DOCTYPE html><html lang="${i18n.language}"><head>
<meta charset="UTF-8">
<title>${safeTitle}</title>
<style>
  *, *::before, *::after { box-sizing: border-box; }
  @page { margin: 2cm 2.5cm; }
  body {
    font-family: 'Georgia', 'Times New Roman', serif;
    font-size: 11pt;
    line-height: 1.8;
    color: #1a1a1a;
    max-width: 800px;
    margin: 0 auto;
    padding: 40px 0;
  }
  /* Headings in the UI sans (no editorial serif titles); the print body
     keeps a serif for long-form readability. One discreet violet rule. */
  h1, h2, h3, h4 { font-family: -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif; letter-spacing: -0.01em; }
  h1 { font-size: 22pt; margin: 0 0 8px; color: #111; border-bottom: 2px solid #534AB7; padding-bottom: 8px; }
  h2 { font-size: 16pt; margin-top: 2em; color: #222; border-bottom: 1px solid #ddd; padding-bottom: 4px; }
  h3 { font-size: 13pt; margin-top: 1.6em; color: #333; }
  h4 { font-size: 11pt; margin-top: 1.4em; }
  p { margin: 0.8em 0; orphans: 3; widows: 3; }
  code { font-family: 'Courier New', monospace; background: #f4f4f4; padding: 2px 5px; border-radius: 3px; font-size: 9.5pt; }
  pre { background: #f8f8f8; border: 1px solid #e0e0e0; padding: 14px 16px; border-radius: 5px; overflow: auto; page-break-inside: avoid; }
  pre code { background: none; padding: 0; }
  blockquote { border-left: 4px solid #aaa; margin: 1em 0; padding: 4px 16px; color: #555; font-style: italic; }
  table { border-collapse: collapse; width: 100%; margin: 1em 0; page-break-inside: avoid; }
  th, td { border: 1px solid #ccc; padding: 7px 12px; text-align: left; }
  th { background: #f0f0f0; font-weight: bold; }
  tr:nth-child(even) { background: #fafafa; }
  ul, ol { margin: 0.6em 0; padding-left: 2em; }
  li { margin: 0.3em 0; }
  a { color: #1a73e8; text-decoration: underline; }
  img { max-width: 100%; height: auto; page-break-inside: avoid; }
  hr { border: none; border-top: 1px solid #ddd; margin: 2em 0; }
  .callout { border-radius: 6px; padding: 12px 16px; margin: 1em 0; page-break-inside: avoid; }
  .callout--note { background: #e8f0fe; border-left: 4px solid #4285f4; }
  .callout--tip { background: #e6f4ea; border-left: 4px solid #34a853; }
  .callout--warning { background: #fef7e0; border-left: 4px solid #fbbc04; }
  .callout--important { background: #fce8e6; border-left: 4px solid #ea4335; }
  .callout--caution { background: #fce8e6; border-left: 4px solid #d62d20; }
  .pdf-header { border-bottom: 1px solid #ddd; margin-bottom: 32px; padding-bottom: 12px; }
  .pdf-header__title { font-size: 24pt; font-weight: bold; margin: 0; }
  .pdf-header__meta { font-size: 9pt; color: #888; margin-top: 4px; }
  @media print {
    body { padding: 0; }
    h2, h3 { page-break-after: avoid; }
    pre, table, figure { page-break-inside: avoid; }
  }
</style>
</head><body>
<div class="pdf-header">
  <div class="pdf-header__title">${safeTitle}</div>
  <div class="pdf-header__meta">${dateStr}</div>
</div>
${exportHtml}
<script>window.onload = function() { window.print(); }<\/script>
</body></html>`);
      win.document.close();
    } catch {
      win?.close();
      setExportError(t('documentPad.exportPdfFailed'));
    }
  };

  const statusLabel =
    saveStatus === 'saving' ? t('editor.saving')
    : saveStatus === 'unsaved' ? t('editor.unsaved')
    : saveStatus === 'conflict' ? t('documentPad.conflictStatus')
    : t('editor.saved');
  const restoreBlockedReason = readOnly
    ? t('guest.readOnly')
    : recoveryDraft
    ? t('documentPad.restoreBlockedDraft')
    : saveStatus !== 'saved' || saveTimer.current
      ? t('documentPad.restoreBlockedSaving')
      : undefined;
  const snapshotBlockedReason = recoveryDraft
    ? t('editor.snapshotResolveDraft')
    : saveStatus !== 'saved' || saveTimer.current
      ? t('editor.snapshotWaitForSave')
      : undefined;
  const manualSnapshot = async () => {
    if (snapshotBlockedReason || snapshotStatus === 'saving') return;
    const snapshotPadId = padId;
    setSnapshotStatus('saving');
    try {
      await createManualSnapshot(snapshotPadId);
      if (padIdRef.current === snapshotPadId) setSnapshotStatus('saved');
    } catch (cause) {
      console.error('Could not confirm manual revision snapshot:', cause);
      if (padIdRef.current === snapshotPadId) setSnapshotStatus('error');
    }
  };
  const snapshotMessage = snapshotStatus === 'saving' ? t('editor.snapshotSaving')
    : snapshotStatus === 'saved' ? t('editor.snapshotSaved')
    : snapshotStatus === 'error' ? t('editor.snapshotFailed')
    : null;
  const allSecondaryMenuItems: MenuItem[] = [
    { id: 'vim', label: vimMode ? t('documentPad.vimDisable') : t('documentPad.vimEnable'),
      icon: <Terminal size={14} />, onSelect: toggleVim },
    { id: 'history', label: t('editor.history'), icon: <History size={14} />,
      onSelect: () => setHistoryOpen(v => !v) },
    ...(sourceUrl ? [{ id: 'source', label: t('documentPad.openOriginalSource'),
      icon: <ExternalLink size={14} />,
      onSelect: () => window.open(sourceUrl, '_blank', 'noopener,noreferrer') }] : []),
    { id: 'snapshot',
      label: snapshotBlockedReason || (snapshotStatus === 'saving' ? t('editor.snapshotSaving') : t('editor.snapshot')),
      icon: <Bookmark size={14} />, disabled: Boolean(snapshotBlockedReason) || snapshotStatus === 'saving',
      onSelect: () => void manualSnapshot() },
    { id: 'clip', label: t('editor.clipTitle'), icon: <Globe size={14} />, disabled: clipping,
      onSelect: () => setClipOpen(true) },
    { id: 'page-block', label: t('documentPad.pageBlock'), icon: <Blocks size={14} />,
      onSelect: () => setPageTag('') },
    { id: 'sync-block', label: t('documentPad.syncInsertTitle'),
      icon: <Blocks size={14} />,
      onSelect: () => setSyncDialog({ open: true, editId: null }) },
    { id: 'export-md', label: t('editor.exportMd'), icon: <Download size={14} />, onSelect: exportMarkdown },
    { id: 'export-pdf', label: t('editor.exportPdf'), icon: <FileText size={14} />, onSelect: exportPdf },
    { id: 'template', label: t('documentPad.saveAsTemplate'), icon: <Save size={14} />,
      onSelect: () => setTemplateOpen(true) },
    ...(onPresent ? [{ id: 'present', label: t('canvas.presentation'),
      icon: <Play size={14} />, onSelect: onPresent }] : []),
  ];
  const secondaryMenuItems = readOnly
    ? allSecondaryMenuItems.filter(item => !READER_HIDDEN_MENU_IDS.has(item.id))
    : allSecondaryMenuItems;
  const saveStatusControl = (
    <>
      <span className={`document-pad__status document-pad__status--${saveStatus}`}>{statusLabel}</span>
      {saveStatus === 'unsaved' && (
        <Button variant="ghost" size="sm" className="document-pad__retry-save" onClick={() => scheduleSave(contentRef.current)}>
          {t('documentPad.retry')}
        </Button>
      )}
    </>
  );

  if (loading) {
    return (
      <div className="document-pad document-pad--loading" role="status" aria-busy="true" aria-label={t('editor.loading')}>
        <Skeleton height={28} width="45%" />
        <Skeleton height={14} />
        <Skeleton height={14} width="92%" />
        <Skeleton height={14} width="78%" />
      </div>
    );
  }

  if (loadError) {
    return (
      <div className="document-pad document-pad--loading document-pad__load-error" role="alert">
        <EmptyState title={loadError} description={t('documentPad.loadErrorDescription')} />
        {recoveryDraft && (
          <Button variant="ghost" size="sm" className="document-pad__retry-save" onClick={recoverLocalDraft}>{t('documentPad.restoreLocalDraft')}</Button>
        )}
        <Button variant="ghost" size="sm" className="document-pad__retry-save" onClick={() => setLoadAttempt(attempt => attempt + 1)}>
          {t('documentPad.retryLoad')}
        </Button>
      </div>
    );
  }

  return (
    <div ref={containerRef} className={`document-pad document-pad--${theme}${focusMode ? ' document-pad--focus' : ''}`}>
      {!readOnly && recoveryDraft && (
        <div className="document-pad__recovery" role="status">
          <span>{t('documentPad.recoveryFound')}</span>
          <div className="document-pad__recovery-actions">
            <Button variant="ghost" size="sm" onClick={recoverLocalDraft}>{t('documentPad.restoreDraft')}</Button>
            <Button variant="ghost" size="sm" onClick={discardLocalDraft}>{t('documentPad.ignore')}</Button>
          </div>
        </div>
      )}
      {!readOnly && saveStatus === 'conflict' && (
        <div className="document-pad__recovery" role="status">
          <span>{t('documentPad.conflictOtherVersion')}</span>
          <div className="document-pad__recovery-actions">
            <Button variant="ghost" size="sm" onClick={() => void resolveSaveConflict()} disabled={conflictResolving}>
              {conflictResolving ? t('documentPad.conflictProtecting') : t('documentPad.keepMyDraft')}
            </Button>
          </div>
          {conflictResolutionError && <span className="document-pad__recovery-error" role="alert">{conflictResolutionError}</span>}
        </div>
      )}
      {!readOnly && draftStorageFailed && saveStatus !== 'saved' && (
        <div className="document-pad__recovery-error" role="alert">
          {t('documentPad.draftStorageFailed')}
        </div>
      )}
      {!focusMode && (
      <div className="document-pad__toolbar" inert={versionRestoring}>
        {readOnly ? (
          <span className="document-pad__status document-pad__read-only" role="status">{t('guest.readOnly')}</span>
        ) : (
        <div className="document-pad__view-btns">
          {(['edit', 'split', 'preview'] as ViewMode[]).map(mode => (
            <Button variant="ghost" size="sm"
              key={mode}
              className={`document-pad__view-btn ${viewMode === mode ? 'active' : ''}`}
              onClick={() => setViewMode(mode)}
              aria-pressed={viewMode === mode}
            >
              {mode === 'edit' ? t('editor.edit') : mode === 'split' ? t('editor.split') : t('editor.preview')}
            </Button>
          ))}
        </div>
        )}
        <div className="document-pad__toolbar-right">
          {isLatex ? (
            <>
              <Button variant="ghost" size="sm"
                className="document-pad__toolbar-btn document-pad__toolbar-btn--compile"
                onClick={() => compileLatex(content)}
                disabled={latexStatus === 'compiling'}
                title={t('documentPad.compileTitle')}
              >
                <Play size={13} /> {t('documentPad.compile')}
              </Button>
              {latexStatus !== 'idle' && (
                <span className={`document-pad__status document-pad__status--${latexStatus === 'ok' ? 'saved' : latexStatus === 'err' ? 'unsaved' : 'saving'}`}>
                  {latexStatus === 'compiling' ? t('documentPad.compiling') : latexStatus === 'ok' ? t('documentPad.pdfReady') : t('documentPad.error')}
                </span>
              )}
              {!readOnly && saveStatusControl}
              <IconButton size="sm" label={t('editor.focus')} className="document-pad__toolbar-btn" onClick={onToggleFocus}>
                <Maximize2 size={14} />
              </IconButton>
            </>
          ) : (
            <>
              {wordCount > 0 && (
                <span className="document-pad__stats" title={`${t('editor.words', { count: wordCount })} · ${t('editor.readingTime', { min: readingTime })}`}>
                  {t('editor.words', { count: wordCount })} · {t('editor.readingTime', { min: readingTime })}
                </span>
              )}
              {wordCount > 0 && <PadStudio key={padId} padId={padId} />}
              {wordCount > 0 && viewMode !== 'edit' && (
                <ListenButton
                  {...(!isLatex ? { padId } : {})}
                  getText={() => previewRef.current?.innerText ?? ''}
                  lang={i18n.language}
                />
              )}
              {flashcardCount > 0 && (
                <Button variant="ghost" size="sm"
                  className={`document-pad__toolbar-btn document-pad__toolbar-btn--flash${viewMode !== 'edit' ? ' active' : ''}`}
                  onClick={() => setViewMode(viewMode === 'edit' ? 'split' : viewMode)}
                  title={t('documentPad.flashcardsTitle', { count: flashcardCount })}
                >
                  <BookOpen size={14} />
                  <span className="document-pad__flash-count">{flashcardCount}</span>
                </Button>
              )}
              {viewMode !== 'edit' && (
                <IconButton size="sm" label={t('editor.toc')} ref={tocButtonRef}
                  className={`document-pad__toolbar-btn ${tocOpen ? 'active' : ''}`}
                  onClick={() => setTocOpen(v => !v)}
                  aria-expanded={tocOpen}
                >
                  <List size={14} />
                </IconButton>
              )}
              {compactToolbar ? (
                <Menu
                  label={<MoreHorizontal size={16} />}
                  ariaLabel={t('documentPad.moreActions')}
                  items={secondaryMenuItems}
                  align="end"
                  size="sm"
                  className="document-pad__overflow-menu"
                />
              ) : (<>
              {!readOnly && (
              <IconButton size="sm" label={vimMode ? t('documentPad.vimDisable') : t('documentPad.vimEnable')}
                className={`document-pad__toolbar-btn${vimMode ? ' active' : ''}`}
                onClick={toggleVim}
                aria-pressed={vimMode}
              >
                <Terminal size={14} />
              </IconButton>
              )}
              <IconButton size="sm" label={t('editor.history')} className="document-pad__toolbar-btn" onClick={() => setHistoryOpen(v => !v)} aria-expanded={historyOpen}>
                <History size={14} />
              </IconButton>
              {sourceUrl && (
                <a
                  className="document-pad__toolbar-btn document-pad__source-link"
                  href={sourceUrl}
                  target="_blank"
                  rel="noreferrer"
                  title={t('documentPad.openOriginalSource')}
                >
                  <ExternalLink size={14} /> {t('documentPad.source')}
                </a>
              )}
              {!readOnly && (<>
              <IconButton size="sm" label={snapshotBlockedReason || (snapshotStatus === 'saving' ? t('editor.snapshotSaving') : t('editor.snapshot'))}
                className="document-pad__toolbar-btn"
                onClick={manualSnapshot}
                disabled={Boolean(snapshotBlockedReason) || snapshotStatus === 'saving'}
              >
                <Bookmark size={14} />
              </IconButton>
              <IconButton size="sm" label={t('editor.clipTitle')} className="document-pad__toolbar-btn" onClick={() => setClipOpen(true)} disabled={clipping}>
                <Globe size={14} />{clipping ? '…' : ''}
              </IconButton>
              </>)}
              <Button variant="ghost" size="sm" className="document-pad__toolbar-btn" onClick={exportMarkdown} title={t('editor.exportMd')} aria-label={t('editor.exportMd')}>
                <Download size={14} /> .md
              </Button>
              <Button variant="ghost" size="sm" className="document-pad__toolbar-btn" onClick={exportPdf} title={t('editor.exportPdf')} aria-label={t('editor.exportPdf')}>
                <FileText size={14} /> PDF
              </Button>
              <IconButton size="sm" label={t('documentPad.saveAsTemplate')}
                className="document-pad__toolbar-btn"
                onClick={() => setTemplateOpen(true)}
              >
                <Save size={14} />
              </IconButton>
              </>)}
              {snapshotMessage && (
                <span
                  className="document-pad__status"
                  role={snapshotStatus === 'error' ? 'alert' : 'status'}
                  aria-live={snapshotStatus === 'error' ? 'assertive' : 'polite'}
                >
                  {snapshotMessage}
                </span>
              )}
              {!readOnly && saveStatusControl}
              {onPresent && !compactToolbar && (
                <IconButton size="sm" label={t('canvas.presentation')} className="document-pad__toolbar-btn" onClick={onPresent}>
                  <Play size={14} />
                </IconButton>
              )}
              <IconButton size="sm" label={t('editor.focus')} className="document-pad__toolbar-btn" onClick={onToggleFocus}>
                <Maximize2 size={14} />
              </IconButton>
            </>
          )}
        </div>
      </div>
      )}

      {!focusMode && (
        <VerificationPanel padId={padId} readOnly={readOnly} />
      )}

      {!focusMode && currentTab && (
        <ProvenanceLine
          variant="full"
          sourceUrl={currentTab.sourceUrl ?? sourceUrl}
          sourceType={currentTab.sourceType}
          sourceAuthor={currentTab.sourceAuthor}
          sourceTransform={currentTab.sourceTransform}
          ingestedAt={currentTab.ingestedAt}
          createdVia={currentTab.createdVia}
        />
      )}

      {focusMode && (
        <IconButton size="sm" label={t('editor.exitFocus')} className="document-pad__focus-exit" onClick={onToggleFocus}>
          <Minimize2 size={15} />
        </IconButton>
      )}

      {exportError && <div className="document-pad__recovery-error" role="alert">{exportError}</div>}

      {historyOpen && (
        <HistoryPanel
          padId={padId}
          canRestore={!restoreBlockedReason}
          {...(restoreBlockedReason ? { restoreBlockedReason } : {})}
          onClose={() => setHistoryOpen(false)}
          onRestoringChange={restoring => {
            if (restoring) restoreStartContent.current = contentRef.current;
            setVersionRestoring(restoring);
          }}
          onRestore={async () => {
            const restoredPadId = padId;
            const restored = await reloadRestoredDocument(restoredPadId);
            if (padIdRef.current !== restoredPadId) return;
            if (restoreStartContent.current !== contentRef.current) {
              throw new Error(t('documentPad.restoreLocalChanges'));
            }
            lastUpdatedAt.current = restored.updatedAt;
            persistedContent.current = restored.content;
            contentRef.current = restored.content;
            setContent(restored.content);
            clearLocalDocumentDraft(restoredPadId);
            setRecoveryDraft(null);
            setSaveStatus('saved');
            onContentChange?.(restored.content);
            setHistoryOpen(false);
          }}
        />
      )}

      <div className="document-pad__body" inert={versionRestoring} aria-busy={versionRestoring}>
        {(viewMode === 'edit' || viewMode === 'split') && (
          <div className="document-pad__editor">
            <Suspense fallback={<div className="document-pad__editor-loading" aria-busy="true" />}>
            <Editor
              value={content}
              onChange={handleChange}
              onMount={(editor, monacoInstance) => {
                monacoRef.current = editor;
                if (!isLatex) registerSlashCommands(monacoInstance);
                setEditorNonce(n => n + 1);
                if (!isLatex && anchorCallbacksRef.current.onRequestCommentAnchor) {
                  // Selection -> floating "comment on selection" button.
                  editor.onDidChangeCursorSelection(event => {
                    const model = editor.getModel();
                    if (!model || event.selection.isEmpty()) {
                      setSelectionDraft(prev => (prev?.source === 'editor' ? null : prev));
                      return;
                    }
                    const anchor = buildAnchor(
                      model.getValue(),
                      model.getOffsetAt(event.selection.getStartPosition()),
                      model.getOffsetAt(event.selection.getEndPosition()),
                    );
                    if (!anchor) {
                      setSelectionDraft(prev => (prev?.source === 'editor' ? null : prev));
                      return;
                    }
                    const editorRect = editor.getDomNode()?.getBoundingClientRect();
                    const visible = editor.getScrolledVisiblePosition(
                      event.selection.getStartPosition(),
                    );
                    setSelectionDraft({
                      anchor,
                      highlight: highlightSelection(model.getValue(),
                        model.getOffsetAt(event.selection.getStartPosition()),
                        model.getOffsetAt(event.selection.getEndPosition())),
                      x: Math.max(8, Math.min(
                        (editorRect?.left ?? 0) + (visible?.left ?? 16),
                        window.innerWidth - 230,
                      )),
                      y: Math.max(8, (editorRect?.top ?? 0) + (visible?.top ?? 16) - 62),
                      source: 'editor',
                    });
                  });
                  editor.onDidScrollChange(() => {
                    setSelectionDraft(prev => (prev?.source === 'editor' ? null : prev));
                  });
                  // Plain click (no drag, empty selection) inside an
                  // anchor highlight opens its thread.
                  let downOffset: number | null = null;
                  editor.onMouseDown(event => {
                    const model = editor.getModel();
                    downOffset = model && event.target.position
                      ? model.getOffsetAt(event.target.position) : null;
                  });
                  editor.onMouseUp(event => {
                    const model = editor.getModel();
                    const selection = editor.getSelection();
                    if (!model || !event.target.position || !selection?.isEmpty()
                      || downOffset === null) return;
                    const offset = model.getOffsetAt(event.target.position);
                    if (Math.abs(offset - downOffset) > 2) return;
                    const hit = resolvedAnchorsRef.current.find(
                      ({ thread, resolution }) => !thread.resolved
                        && resolution.status !== 'orphan'
                        && offset >= (resolution as { start: number }).start
                        && offset <= (resolution as { end: number }).end,
                    );
                    if (hit) {
                      anchorCallbacksRef.current.onOpenCommentThread?.((hit.thread.highlight ? 'highlight:' : '') + hit.thread.threadId);
                    }
                  });
                }
              }}
              language={isLatex ? 'latex' : 'markdown'}
              theme={monacoTheme}
              options={{
                ariaLabel: t(isLatex ? 'editor.latexEditorLabel' : 'editor.markdownEditorLabel'),
                readOnly: versionRestoring,
                wordWrap: 'on',
                minimap: { enabled: false },
                // 16px on phones: Monaco's textarea is excluded from the
                // global anti-iOS-zoom rule, so the editor itself must
                // not run under 16px there (issue #117).
                fontSize: editorFontSize(14, window.innerWidth),
                lineHeight: editorFontSize(14, window.innerWidth) >= 16 ? 24 : 22,
                padding: { top: 20, bottom: 20 },
                scrollBeyondLastLine: false,
                renderLineHighlight: 'none',
                overviewRulerBorder: false,
                hideCursorInOverviewRuler: true,
                lineNumbers: isLatex ? 'on' : 'off',
                glyphMargin: false,
                folding: false,
                lineDecorationsWidth: 16,
                lineNumbersMinChars: 0,
                fontFamily: '"JetBrains Mono", "Fira Code", "Cascadia Code", monospace',
              }}
            />
            </Suspense>
            <div
              ref={vimStatusRef}
              className="document-pad__vim-status"
              style={{ display: vimMode && !isLatex ? 'block' : 'none' }}
            />
          </div>
        )}

        {(viewMode === 'preview' || viewMode === 'split') && (
          <div className="document-pad__preview-wrap">
            {isLatex ? (
              latexPdfUrl ? (
                <>
                  <iframe
                    className="document-pad__latex-pdf"
                    src={latexPdfUrl}
                    title={t('documentPad.pdfPreview')}
                  />
                  {latexLog && latexStatus === 'err' && (
                    <div className="document-pad__latex-log">
                      <pre>{latexLog}</pre>
                    </div>
                  )}
                </>
              ) : (
                <div className="document-pad__latex-placeholder">
                  <Play size={32} />
                  <span>{t('documentPad.latexPlaceholderPrefix')}<strong>{t('documentPad.compile')}</strong>{t('documentPad.latexPlaceholderSuffix')}</span>
                  {latexStatus === 'err' && latexLog && (
                    <pre className="document-pad__latex-log-inline">{latexLog}</pre>
                  )}
                </div>
              )
            ) : (
              <>
                {tocOpen && (
                  <div className="document-pad__toc">
                    <div className="document-pad__toc-header">
                      <span>{t('documentPad.tocTitle')}</span>
                      <IconButton size="sm" label={t('documentPad.closeToc')} onClick={closeToc}>×</IconButton>
                    </div>
                    {tocItems.length === 0 ? (
                      <p className="document-pad__toc-empty">{t('documentPad.tocEmpty')}</p>
                    ) : (
                    <nav ref={tocListRef} className="document-pad__toc-list" aria-label={t('documentPad.tocTitle')} onKeyDown={onTocKeyDown}>
                      {tocItems.map((item) => (
                        <Button variant="ghost" size="sm"
                          key={item.slug}
                          className={`document-pad__toc-item document-pad__toc-item--h${item.level}${item.slug === tocActiveSlug ? ' document-pad__toc-item--active' : ''}`}
                          aria-current={item.slug === tocActiveSlug ? 'true' : undefined}
                          onClick={() => scrollToHeading(item.slug)}
                        >
                          {item.text}
                        </Button>
                      ))}
                    </nav>
                    )}
                  </div>
                )}
                {videoMeta && (
                  <div className="document-pad__video-wrap">
                    <VideoEmbed
                      ref={videoRef}
                      meta={videoMeta}
                      {...(!readOnly && videoBundle?.transcript_segments?.length ? { onRegenerate: regenerateReport } : {})}
                      regenerateBusy={regenBusy}
                      regenerateProgress={regenProgress}
                    />
                  </div>
                )}
                <RelatedPadsPanel related={related} notIndexed={notIndexed} onSelectPad={onSelectPad} />
                <Reader key={padId} padId={padId} preview={previewRef}
                  hasBooks={saveStatus === 'saved' && /application\/epub\+zip|\.epub\]/i.test(content)}
                  attach={readOnly ? undefined : link => {
                    if (padIdRef.current !== padId || readOnlyRef.current) return false;
                    const next = contentRef.current + link;
                    if (new Blob([JSON.stringify({ content: next })]).size > 1_999_000) return false;
                    handleChange(next);
                    return true;
                  }}
                />
                <div
                  ref={previewRef}
                  className="document-pad__preview"
                  dangerouslySetInnerHTML={{ __html: renderedHtml }}
                />
                <PageBlocks html={renderedHtml} preview={previewRef} padId={padId} onSelectPad={onSelectPad} />
                {backlinksFailed && (
                  <div className="document-pad__backlinks document-pad__backlinks--error" role="status">
                    <div className="document-pad__backlinks-title">
                      <Link size={13} />
                      {t(backlinks.length ? 'dashboard.moreFailed' : 'documentPad.backlinksFailed')}
                    </div>
                  </div>
                )}
                {backlinks.length > 0 && (
                  <div className="document-pad__backlinks">
                    <div className="document-pad__backlinks-title">
                      <Link size={13} />
                      {t('editor.backlinks', { count: linkPage?.total ?? (linkPage?.has_more ? `${backlinks.length}+` : backlinks.length) })}
                    </div>
                    <div className="document-pad__backlinks-list" onKeyDown={onBacklinksKeyDown}>
                      {backlinks.map(bl => (
                        <Button variant="ghost" size="sm"
                          key={bl.id}
                          className="document-pad__backlink-item"
                          tabIndex={bl.id === backlinkTabStopId ? 0 : -1}
                          onFocus={() => setRovingBacklinkId(bl.id)}
                          onClick={() => onSelectPad?.(bl.id)}
                        >
                          {bl.display_name}
                        </Button>
                      ))}
                    </div>
                    {linkPage?.has_more && (
                      <button type="button" disabled={loadingLinks} onClick={loadMoreLinks}>
                        {t(loadingLinks ? 'editor.loading' : 'dashboard.moreItems')}
                      </button>
                    )}
                  </div>
                )}
              </>
            )}
          </div>
        )}
      </div>

      {selectionDraft && anchorsEnabled && (
        <div className="document-pad__comment-selection"
          style={{ left: selectionDraft.x, top: selectionDraft.y }}
          onMouseDown={event => event.preventDefault()}>
          <button type="button" aria-label={t('comments.commentSelection')} onClick={() => {
            anchorCallbacksRef.current.onRequestCommentAnchor?.(selectionDraft.anchor);
            setSelectionDraft(null);
          }}><MessageSquare size={15} aria-hidden="true" /></button>
          {selectionDraft.highlight && (!readOnly || padRole?.role === 'commenter') && <button type="button" onClick={() => {
            if (selectionDraft.highlight) anchorCallbacksRef.current.onRequestCommentAnchor?.(selectionDraft.highlight, true);
            setSelectionDraft(null);
          }}>{t('highlights.add')}</button>}
        </div>
      )}
      <Dialog open={clipOpen} onClose={() => setClipOpen(false)} title={t('editor.clipTitle')}>
        <Input label={t('editor.clipPrompt')} value={clipValue} onChange={e => setClipValue(e.target.value)} placeholder="https://…" autoFocus />
        <div className="document-pad__dialog-actions">
          <Button variant="ghost" onClick={() => setClipOpen(false)}>{t('documentPad.cancel')}</Button>
          <Button loading={clipping} disabled={!clipValue.trim()} onClick={() => { setClipOpen(false); void clipUrl(clipValue); }}>{t('documentPad.import')}</Button>
        </div>
      </Dialog>
      <Dialog open={pageTag !== null} onClose={() => setPageTag(null)} title={t('documentPad.pageBlock')}>
        <p>{t('documentPad.pageHelp')}</p>
        <Input label={t('documentPad.pageTag')} value={pageTag ?? ''} autoFocus
          onChange={event => setPageTag(event.target.value)} />
        <Button disabled={!!pageTag?.trim() && !validPageTag(tag)} onClick={() => {
          insertBlock('```pages\n' + (tag ? '#' + tag : 'recent') + '\n```');
          setPageTag(null);
        }}>{t('documentPad.syncInsert')} · {tag ? '#' + tag : t('documentPad.recentPages')}</Button>
      </Dialog>
      <SyncBlockDialog
        open={syncDialog.open}
        editId={syncDialog.editId}
        workspaceId={currentTab?.workspaceId}
        onClose={() => setSyncDialog({ open: false, editId: null })}
        onInsert={id => insertBlock(syncBlockSyntax(id))}
        onSaved={block => setSyncBlocks(prev => ({ ...prev, [block.id]: block }))}
      />
      <Dialog open={templateOpen} onClose={() => setTemplateOpen(false)} title={t('documentPad.saveAsTemplate')}>
        <Input label={t('documentPad.templateName')} value={templateName} onChange={e => setTemplateName(e.target.value)} autoFocus />
        <div className="document-pad__dialog-actions">
          <Button variant="ghost" onClick={() => setTemplateOpen(false)}>{t('documentPad.cancel')}</Button>
          <Button disabled={!templateName.trim()} onClick={saveTemplate}>{t('documentPad.save')}</Button>
        </div>
      </Dialog>
    </div>
  );
};

export default DocumentPad;
