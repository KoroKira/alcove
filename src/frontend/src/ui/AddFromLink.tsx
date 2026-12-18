import React, { useState, useRef, useEffect } from 'react';
import {
  X, Link2, FileText, Youtube, Globe, Loader2, CheckCircle, AlertCircle, FilePlus2, Mic,
  User, CalendarDays, Headphones,
  PlayCircle, XCircle, Podcast,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Tab } from '../hooks/usePadTabs';
import { serializeVideoMeta, VideoMeta, type VideoChapter } from '../lib/videoMeta';
import type { TranscriptSegment } from '../lib/videoReport';
import './AddFromLink.scss';
import { apiFetch } from '../api/client';
import { Select } from './primitives';
import IngestSuggestions, { type IngestSelection } from './IngestSuggestions';
import { aiOutputProvenanceMarkdown, newAiProvenance } from '../lib/chatTypes';

interface Props {
  onClose: () => void;
  /** Pre-fill the URL field and auto-start ingestion (chantier #12's
   * bookmarklet: `?add=<url>` on app load routes here). */
  initialUrl?: string | undefined;
  /** Called with the created/updated pad id so App can refetch + select it. */
  onCreated: (id: string) => void;
  tabs: Tab[];
}

/** Extractor metadata: known fields typed, anything else the backend
 * sends is preserved verbatim for the video-meta persistence round-trip. */
interface IngestedMetadata {
  source_url?: string;
  description?: string;
  author?: string;
  duration?: number;
  chapters?: VideoChapter[];
  transcript_segments?: TranscriptSegment[];
  upload_date?: string;
  video_id?: string;
  thumbnail?: string;
  filename?: string;
  language?: string;
  diarized?: boolean;
  has_transcript?: boolean;
  whisper_language?: string;
  [key: string]: unknown;
}

interface Ingested {
  title: string;
  markdown: string;
  metadata: IngestedMetadata;
  source_type: 'web' | 'pdf' | 'youtube' | 'media' | 'audio';
}

type ActionKey = 'summarize' | 'extractinfo' | 'links' | 'rag';

type Source = { kind: 'file'; file: File } | { kind: 'url'; url: string };

interface QueueItem {
  id: string;
  source: Source;
  label: string;
  status: 'pending' | 'running' | 'done' | 'error';
  message?: string | undefined;
  padId?: string | undefined;
}

const SOURCE_ICON = {
  web: <Globe size={14} />, pdf: <FileText size={14} />, youtube: <Youtube size={14} />, media: <Mic size={14} />, audio: <Podcast size={14} />,
};

function detectType(url: string): 'youtube' | 'audio' | 'web' {
  if (/youtube\.com|youtu\.be/.test(url)) return 'youtube';
  // Direct audio file or podcast RSS feed -> /api/ingest/audio (Whisper).
  // Extensionless episode URLs stay 'web' here; the backend also sniffs
  // Content-Type, but only when routed to the audio endpoint.
  try {
    const path = new URL(url).pathname.toLowerCase();
    if (/\.(mp3|m4a|aac|ogg|opus|wav|flac)$/.test(path)) return 'audio';
    if (/\.(rss|xml|atom)$/.test(path) || /\/(feed|rss)\/?$/.test(path)) return 'audio';
  } catch { /* not a URL yet */ }
  return 'web';
}

function isMediaFile(f: File): boolean {
  return f.type.startsWith('audio/') || f.type.startsWith('video/');
}

function fmtDate(d?: string): string {
  if (!d) return '';
  const m = /^(\d{4})(\d{2})(\d{2})$/.exec(d);
  return m ? `${m[1]}-${m[2]}-${m[3]}` : d;
}

/** Generic SSE consumer for the report-generating endpoints — they all speak
 * the same `{kind: 'progress'|'document'|'error', msg?, content?, error?}`
 * dialect, so a single helper covers both /structure-document and
 * /video-report. */
async function consumeReportStream(
  endpoint: string,
  payload: unknown,
  onProgress: (msg: string) => void,
): Promise<string> {
  const resp = await apiFetch(endpoint, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!resp.ok || !resp.body) throw new Error(`report error ${resp.status}`);
  const reader = resp.body.getReader();
  const dec = new TextDecoder();
  let buf = '', doc = '';
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const lines = buf.split('\n'); buf = lines.pop() || '';
    for (const line of lines) {
      if (!line.startsWith('data: ')) continue;
      const d = line.slice(6);
      if (d === '[DONE]') continue;
      try {
        const o = JSON.parse(d);
        if (o.kind === 'progress' && o.msg) onProgress(o.msg);
        else if (o.kind === 'document') doc = o.content || '';
        else if (o.kind === 'error') throw new Error(o.error || 'report failed');
      } catch { /* ignore malformed events */ }
    }
  }
  return doc.trim();
}

async function structureDocument(
  content: string, title: string, lang: string, length: string, onProgress: (msg: string) => void,
): Promise<string> {
  // Client-side map-reduce against the local Ollama (Phase 3B). Wraps the
  // aiPrompts.structureDocument helper into the same "progress log + final
  // string" shape the surrounding runActions loop already expects.
  const { structureDocument: runStructure } = await import('../lib/aiPrompts');
  const model = localStorage.getItem('pad-ws-ai-model') || 'llama3.2';
  const L: 'fr' | 'en' = lang === 'fr' ? 'fr' : 'en';
  const LEN: 'short' | 'long' = length === 'short' ? 'short' : 'long';
  let doc = '';
  let lastError: string | null = null;
  await runStructure(model, content, title, L, LEN, (e) => {
    if (e.kind === 'progress' && e.msg) onProgress(e.msg);
    else if (e.kind === 'document') doc = e.content || '';
    else if (e.kind === 'error') lastError = e.error || 'structure failed';
  });
  if (lastError && !doc) throw new Error(lastError);
  return doc.trim();
}

/** Video-specific report: feeds the timestamped transcript + chapters to the
 * dedicated endpoint so the model can cite [MM:SS] anchors. */
async function videoReport(
  ing: Ingested, lang: string, onProgress: (msg: string) => void,
): Promise<string> {
  const md = ing.metadata || {};
  const { videoReport: runVideoReport } = await import('../lib/videoReport');
  const model = localStorage.getItem('pad-ws-ai-model') || 'llama3.2';
  const L: 'fr' | 'en' = lang === 'fr' ? 'fr' : 'en';
  let doc = '';
  let lastError: string | null = null;
  await runVideoReport(model, {
    title: ing.title,
    ...(md.source_url !== undefined ? { url: md.source_url } : {}),
    description: md.description ?? '',
    author: md.author ?? '',
    ...(md.duration !== undefined ? { duration: md.duration } : {}),
    chapters: md.chapters || [],
    transcript_segments: md.transcript_segments || [],
    lang: L,
  }, (e) => {
    if (e.kind === 'progress' && e.msg) onProgress(e.msg);
    else if (e.kind === 'document') doc = e.content || '';
    else if (e.kind === 'error') lastError = e.error || 'video report failed';
  });
  if (lastError && !doc) throw new Error(lastError);
  return doc.trim();
}

export default function AddFromLink({ onClose, onCreated, tabs, initialUrl }: Props) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language.startsWith('fr') ? 'fr' : 'en';

  const [url, setUrl] = useState(initialUrl ?? '');
  const [files, setFiles] = useState<File[]>([]);
  const [ingested, setIngested] = useState<Ingested | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [step, setStep] = useState<'input' | 'preview' | 'processing' | 'done' | 'queue'>('input');
  const [logs, setLogs] = useState<string[]>([]);
  const [transcribing, setTranscribing] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const [actions, setActions] = useState<Record<ActionKey, boolean>>({
    summarize: true, extractinfo: false, links: false, rag: true,
  });
  // Lot B: tags / suggested questions / folder are proposed in the
  // preview and only this validated selection is applied at creation.
  const [selection, setSelection] = useState<IngestSelection>({ tags: [], cards: [], folder: null });
  const onSelectionChange = React.useCallback((next: IngestSelection) => setSelection(next), []);
  const [target, setTarget] = useState<string>('new'); // 'new' | padId
  const [length, setLength] = useState<'short' | 'long'>('long');
  // Speaker diarization: only offered when the server tells us it's set up
  // (pyannote installed + HF_TOKEN present). Silently hidden otherwise so
  // we don't tease a feature the user can't actually enable.
  const [diarizeAvailable, setDiarizeAvailable] = useState<null | { on: boolean; reason?: string }>(null);
  const [diarize, setDiarize] = useState(false);
  React.useEffect(() => {
    apiFetch('/api/ai/diarization-status')
      .then(r => r.json())
      .then(d => setDiarizeAvailable({ on: !!d.available, reason: d.reason }))
      .catch(() => setDiarizeAvailable({ on: false, reason: 'offline' }));
  }, []);

  // Ingest dedupe (#121): same canonical source already in the workspace.
  const [duplicate, setDuplicate] = useState<{ pad_id: string; display_name: string } | null>(null);
  const [queue, setQueue] = useState<QueueItem[]>([]);
  const [queueRunning, setQueueRunning] = useState(false);

  const toggle = (k: ActionKey) => setActions(a => ({ ...a, [k]: !a[k] }));
  const file = files[0] ?? null;

  /* ── Fetch a single source (file or url) → Ingested. No state side-effects,
   *    so it's usable both for the single-item flow and the batch queue. ── */
  const ingestOne = async (source: Source): Promise<Ingested> => {
    if (source.kind === 'file' && isMediaFile(source.file)) {
      const fd = new FormData();
      fd.append('file', source.file);
      if (diarize) fd.append('diarize', 'true');
      const resp = await apiFetch('/api/ingest/media/transcribe', { method: 'POST', body: fd });
      if (!resp.ok) {
        const e = await resp.json().catch(() => ({}));
        throw new Error(e.detail || t('addFromLink.errorStatus', { status: resp.status }));
      }
      const d = await resp.json();
      return {
        title: source.file.name.replace(/\.[^/.]+$/, ''),
        markdown: d.transcript,
        metadata: {
          filename: source.file.name,
          language: d.language,
          transcript_segments: Array.isArray(d.segments) ? d.segments : [],
          diarized: !!d.diarized,
        },
        source_type: 'media',
      };
    }
    let resp: Response;
    if (source.kind === 'file') {
      const fd = new FormData(); fd.append('file', source.file);
      resp = await apiFetch('/api/ingest/pdf', { method: 'POST', body: fd });
    } else {
      const type = detectType(source.url);
      resp = await apiFetch(`/api/ingest/${type}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(type === 'audio' ? { url: source.url, diarize } : { url: source.url }),
      });
    }
    if (!resp.ok) {
      const e = await resp.json().catch(() => ({}));
      throw new Error(e.detail || t('addFromLink.errorStatus', { status: resp.status }));
    }
    return await resp.json();
  };

  /* ── Step 1 (single item): ingest ── */
  const ingest = async () => {
    setError(null);
    setLoading(true);
    try {
      const urlLines = url.split('\n').map(s => s.trim()).filter(Boolean);
      const source: Source = file ? { kind: 'file', file } : { kind: 'url', url: urlLines[0] ?? '' };
      const data = await ingestOne(source);
      setIngested(data);
      setSelection({ tags: [], cards: [], folder: null });
      setDuplicate(null);
      const sourceUrl = typeof data.metadata?.source_url === 'string'
        ? data.metadata.source_url : null;
      if (sourceUrl) {
        try {
          const resp = await apiFetch(`/api/pad/by-source?url=${encodeURIComponent(sourceUrl)}`);
          const found = resp.ok ? await resp.json() : null;
          if (found?.exists) setDuplicate(found);
        } catch { /* dedupe check is advisory */ }
      }
      setStep('preview');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  };

  // Bookmarklet entry point (chantier #12): auto-start ingestion once, on
  // mount, when the app opened this dialog with a URL already known.
  useEffect(() => {
    if (initialUrl) ingest();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* ── Whisper: transcribe a captionless video locally ── */
  const transcribe = async () => {
    if (!ingested) return;
    setError(null);
    setTranscribing(true);
    try {
      const r = await apiFetch('/api/ingest/youtube/transcribe', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: ingested.metadata.source_url, diarize }),
      });
      if (!r.ok) {
        const e = await r.json().catch(() => ({}));
        throw new Error(e.detail || t('addFromLink.errorStatus', { status: r.status }));
      }
      const d = await r.json();
      // Persist the timestamped segments so the video-report endpoint can
      // consume them; keep the plain transcript in the visible markdown for
      // the source note that gets archived.
      setIngested({
        ...ingested,
        markdown: `${ingested.markdown}\n\n## ${t('addFromLink.transcriptHeading')}\n\n${d.transcript}`,
        metadata: {
          ...ingested.metadata,
          has_transcript: true,
          transcript_segments: Array.isArray(d.segments) ? d.segments : (ingested.metadata.transcript_segments || []),
          whisper_language: d.language,
        },
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setTranscribing(false);
    }
  };

  /* ── Markdown builders ── */
  const buildHeader = (ing: Ingested): string => {
    const md = ing.metadata || {};
    const src = md.source_url ? `[${md.source_url}](${md.source_url})` : '';
    const author = md.author ? ` · ${md.author}` : '';
    const date = md.upload_date ? ` · ${fmtDate(md.upload_date)}` : '';
    return `> [!NOTE] Source\n> ${[src].filter(Boolean).join('')}${author}${date}`;
  };

  // The clean digest note. The raw transcript lives in a separate source note
  // (in the "Sources" folder) that we wikilink to — keeping this note readable.
  //
  // For YouTube sources we also emit an `<!-- alcove:video … -->` comment as
  // the very first line so DocumentPad can mount the inline player and turn
  // `[MM:SS]` anchors into jump-to-time buttons. The comment is invisible in
  // the rendered preview (browsers hide comment nodes).
  const buildDigest = (ing: Ingested, body: string, sourceTitle: string): string => {
    const md = ing.metadata || {};
    const parts: string[] = [];
    if (ing.source_type === 'youtube') {
      const meta: VideoMeta = {
        id: md.video_id || undefined,
        url: md.source_url || undefined,
        thumbnail: md.thumbnail || undefined,
        duration: typeof md.duration === 'number' ? md.duration : undefined,
        author: md.author || undefined,
        chapters: Array.isArray(md.chapters) ? md.chapters : undefined,
      };
      if (meta.id || meta.url) parts.push(serializeVideoMeta(meta));
    }
    parts.push(`# ${ing.title}`);
    parts.push(buildHeader(ing));
    if (body) parts.push(body);
    parts.push(`## ${t('addFromLink.notesHeading')}\n\n`);
    parts.push(`---\n\n> ${t('addFromLink.fullSource')} : [[${sourceTitle}]]`);
    return parts.join('\n\n');
  };

  // The source note: the full raw content, archived and citable.
  const buildSourceNote = (ing: Ingested): string => {
    const label = ing.source_type === 'youtube' || ing.source_type === 'media' || ing.source_type === 'audio' ? 'Transcript' : t('addFromLink.rawContent');
    return [`# ${ing.title} — source`, buildHeader(ing), `## ${label}\n\n${ing.markdown}`].join('\n\n');
  };

  const log = (s: string) => setLogs(l => [...l, s]);

  /* ── Shared: summarize + extract-info + archive source note + flashcards +
   *    links → final Markdown content, ready to be written into a pad.
   *    Used by both the single-item flow and the batch queue. ── */
  const buildContent = async (
    ing: Ingested, actionsSel: Record<ActionKey, boolean>, len: 'short' | 'long', onStep: (s: string) => void,
  ): Promise<{ content: string }> => {
    let body = '';
    if (actionsSel.summarize) {
      // Video sources get the dedicated pipeline: chapter-aware chunking,
      // timestamped citations, quotes with anchor points. Falls back to the
      // generic map-reduce if there are no transcript segments (rare).
      const md = ing.metadata || {};
      const hasVideoSegments = ing.source_type === 'youtube'
        && Array.isArray(md.transcript_segments)
        && md.transcript_segments.length > 0;
      if (hasVideoSegments) {
        onStep(t('addFromLink.videoAnalysis'));
        try {
          body = await videoReport(ing, lang, onStep);
        } catch (e) {
          onStep(t('addFromLink.videoReportUnavailable'));
          body = await structureDocument(ing.markdown, ing.title, lang, len, onStep);
        }
      } else {
        onStep(t('addFromLink.structuredAnalysis'));
        body = await structureDocument(ing.markdown, ing.title, lang, len, onStep);
      }
    }

    if (actionsSel.extractinfo) {
      onStep(t('addFromLink.extractingKeyInfo'));
      try {
        const { extractInfo } = await import('../lib/aiPrompts');
        const model = localStorage.getItem('pad-ws-ai-model') || 'llama3.2';
        const { info } = await extractInfo(model, ing.markdown, lang as 'fr' | 'en');
        if (info) body += `\n\n## ${t('addFromLink.keyInfoHeading')}\n\n${info}`;
      } catch { onStep(t('addFromLink.keyInfoUnavailable')); }
    }

    // Archive the raw content as a separate "source" note in a Sources folder,
    // wikilinked from the digest.
    onStep(t('addFromLink.sourceNoteStep'));
    const sourceTitle = `${ing.title} — source`.slice(0, 100);
    try {
      const sr = await apiFetch('/api/pad/new', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pad_type: 'document', display_name: sourceTitle }),
      });
      if (sr.ok) {
        const sourceId = (await sr.json()).id;
        await apiFetch(`/api/pad/${sourceId}/doc`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ content: buildSourceNote(ing), format: 'markdown' }),
        });
        await apiFetch(`/api/pad/${sourceId}/folder`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ folder: 'Sources' }),
        });
      }
    } catch { onStep(t('addFromLink.sourceNoteFailed')); }

    let content = buildDigest(ing, body, sourceTitle);


    const usedAi = Boolean(body) || actionsSel.links;
    if (actionsSel.links && tabs.length) {
      onStep(t('addFromLink.searchingLinks'));
      try {
        const { suggestLinks } = await import('../lib/aiPrompts');
        const model = localStorage.getItem('pad-ws-ai-model') || 'llama3.2';
        const suggs = await suggestLinks(model, ing.markdown, tabs.map(t => t.title), lang as 'fr' | 'en');
        if (suggs.length) content += `\n\n## ${t('addFromLink.linksHeading')}\n\n${suggs.map(s => `- [[${s}]]`).join('\n')}`;
      } catch { onStep(t('addFromLink.linksUnavailable')); }
    }

    // #255: summary/extract/links are model output; the marking is
    // written into the pad so it travels with the content.
    if (usedAi) {
      const model = localStorage.getItem('pad-ws-ai-model') || 'llama3.2';
      content += aiOutputProvenanceMarkdown(newAiProvenance(model));
    }
    return { content };
  };

  /* ── Kept suggested questions -> FSRS review queue (server, deduped).
   *    Only cards the user kept in the preview reach this; re-ingesting
   *    never resets an existing schedule. ── */
  const pushReviewCards = async (
    padId: string, title: string,
    cards: { question: string; answer: string }[],
    onStep: (s: string) => void,
  ): Promise<void> => {
    if (!cards.length) return;
    try {
      const resp = await apiFetch('/api/review/cards', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          cards: cards.map(c => ({
            question: c.question, answer: c.answer,
            pad_id: padId, pad_title: title.slice(0, 200), origin: 'generated',
            ...(selection.aiProvenance
              ? {
                  ai_provenance: {
                    ...(selection.aiProvenance.model ? { model: selection.aiProvenance.model } : {}),
                    ...(selection.aiProvenance.generatedAt ? { generated_at: selection.aiProvenance.generatedAt } : {}),
                    ...(selection.aiProvenance.generationId ? { generation_id: selection.aiProvenance.generationId } : {}),
                  },
                }
              : {}),
          })),
          today: Math.floor(Date.now() / 86400000),
        }),
      });
      if (resp.ok) {
        const d = await resp.json().catch(() => ({}));
        onStep(t('addFromLink.cardsQueued', { count: d.created ?? cards.length }));
      }
    } catch { onStep(t('addFromLink.flashcardsUnavailable')); }
  };

  /* ── RAG indexing, applied after a pad already exists. Tags/folder are
   *    NOT here: they come from the validated preview selection only. ── */
  const applyPostActions = async (
    padId: string, ing: Ingested, actionsSel: Record<ActionKey, boolean>, onStep: (s: string) => void,
  ): Promise<void> => {
    void ing;

    if (actionsSel.rag) {
      onStep(t('addFromLink.ragIndexing'));
      try {
        const { indexPad } = await import('../lib/rag');
        await indexPad(padId);
      } catch { onStep(t('addFromLink.ragUnavailable')); }
    }
  };

  /* ── Step 2 (single item): create pad + run actions ── */
  const run = async () => {
    if (!ingested) return;
    setStep('processing');
    setLogs([]);
    try {
      const built = await buildContent(ingested, actions, length, log);
      const content = selection.cards.length
        ? `${built.content}\n\n---\n\n## ${t('addFromLink.flashcardsHeading')}\n\n`
          + selection.cards.map(c => `Q: ${c.question}\nA: ${c.answer}`).join('\n\n')
          + aiOutputProvenanceMarkdown(selection.aiProvenance)
        : built.content;

      let padId: string;
      if (target === 'new') {
        log(t('addFromLink.creatingPad'));
        const cr = await apiFetch('/api/pad/new', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ pad_type: 'document', display_name: ingested.title.slice(0, 100) }),
        });
        if (!cr.ok) throw new Error(t('addFromLink.padCreateFailed'));
        padId = (await cr.json()).id;
        await apiFetch(`/api/pad/${padId}/doc`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ content, format: 'markdown' }),
        });
      } else {
        log(t('addFromLink.addingToExisting'));
        padId = target;
        const cur = await apiFetch(`/api/pad/${padId}`).then(r => r.json()).catch(() => ({}));
        const prev = (cur?.data?.content ?? cur?.content ?? '') as string;
        await apiFetch(`/api/pad/${padId}/doc`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ content: `${prev}\n\n${content}`, format: 'markdown' }),
        });
      }

      await pushReviewCards(padId, ingested.title, selection.cards, log);
      await applySelection(padId, target === 'new');
      await applyPostActions(padId, ingested, actions, log);
      await persistVideoMeta(padId, ingested);
      await persistThumbnail(padId, ingested);

      log(t('addFromLink.done'));
      setStep('done');
      onCreated(padId);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setStep('preview');
    }
  };

  /** Apply the validated preview selection: accepted tags (merged with
   * the target pad's own tags) and, for a new pad only, the accepted
   * folder. Never called with unreviewed suggestions. */
  const applySelection = async (padId: string, isNewPad: boolean): Promise<void> => {
    if (selection.tags.length) {
      const existing = isNewPad ? [] : (tabs.find(tab => tab.id === padId)?.tags ?? []);
      const tags = [...new Set([...existing, ...selection.tags])].slice(0, 20);
      try {
        await apiFetch(`/api/pad/${padId}/tags`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ tags }),
        });
        log(t('addFromLink.suggestTagsApplied', { count: selection.tags.length }));
      } catch { log(t('addFromLink.tagsUnavailable')); }
    }
    if (isNewPad && selection.folder) {
      try {
        await apiFetch(`/api/pad/${padId}/folder`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ folder: selection.folder }),
        });
        log(t('addFromLink.suggestFolderApplied', { folder: selection.folder }));
      } catch { /* folder stays unset; the pad itself is created */ }
    }
  };

  /** Push the extracted card metadata (preview image + source URL) to the
   * pad in a single round-trip. Preview comes from whichever extractor
   * found one (YouTube API for videos, og:image for web pages, rendered
   * page 1 for PDFs). Source URL powers the "favicon + domain" line on
   * the Dashboard card, à la Recall. Silent on failure — a missing card
   * meta just falls back to the type-based iconic placeholder. */
  const persistThumbnail = async (padId: string, ing: Ingested): Promise<void> => {
    const md = ing.metadata || {};
    const thumbnail_url = typeof md.thumbnail === 'string' ? md.thumbnail : undefined;
    const source_url = typeof md.source_url === 'string' ? md.source_url : undefined;
    const body: Record<string, string | null> = {};
    if (thumbnail_url !== undefined) body.thumbnail_url = thumbnail_url;
    if (source_url !== undefined) body.source_url = source_url;
    // Provenance (#121): type, author and how the text was produced —
    // verbatim transcript vs subtitles vs extracted article stays visible.
    if (ing.source_type) body.source_type = ing.source_type;
    if (typeof md.author === 'string' && md.author) body.source_author = md.author;
    body.source_transform = ing.source_type === 'youtube'
      ? (md.has_transcript ? 'subtitles' : 'transcript')
      : ing.source_type === 'media' || ing.source_type === 'audio' ? 'transcript'
      : ing.source_type === 'pdf' ? 'extract'
      : 'extract';
    try {
      await apiFetch(`/api/pad/${padId}/card-meta`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    } catch { /* non-fatal */ }
  };

  /** Attach the video block (chapters + segments + ids) to a pad so the
   * DocumentPad Regenerate button can re-run /video-report without needing
   * to re-hit YouTube. No-op for non-video ingests. */
  const persistVideoMeta = async (padId: string, ing: Ingested): Promise<void> => {
    const md = ing.metadata || {};
    const hasSegments = Array.isArray(md.transcript_segments) && md.transcript_segments.length > 0;
    if (ing.source_type !== 'youtube' && ing.source_type !== 'media' && ing.source_type !== 'audio') return;
    if (!hasSegments && !md.video_id) return;
    try {
      await apiFetch(`/api/pad/${padId}/video-meta`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          video_id: md.video_id ?? null,
          url: md.source_url ?? null,
          thumbnail: md.thumbnail ?? null,
          duration: typeof md.duration === 'number' ? md.duration : null,
          author: md.author ?? null,
          chapters: md.chapters ?? null,
          transcript_segments: md.transcript_segments ?? null,
          language: md.language ?? md.whisper_language ?? null,
          diarized: md.diarized ?? null,
        }),
      });
    } catch { /* non-fatal — regenerate button will fall back to a plain re-fetch */ }
  };

  /* ── Batch: ingest + process one queue item into its own new pad. ── */
  const processOne = async (
    ing: Ingested, onStep: (s: string) => void,
  ): Promise<string> => {
    const { content } = await buildContent(ing, actions, length, onStep);
    onStep(t('addFromLink.creatingPad'));
    const cr = await apiFetch('/api/pad/new', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pad_type: 'document', display_name: ing.title.slice(0, 100) }),
    });
    if (!cr.ok) throw new Error(t('addFromLink.padCreateFailed'));
    const padId = (await cr.json()).id;
    await apiFetch(`/api/pad/${padId}/doc`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content, format: 'markdown' }),
    });
    // Batch queue: no per-item keep/discard, so no tags/cards/folder are
    // applied silently here. Suggestions live in the single-item preview.
    onStep(t('addFromLink.suggestQueueSkipped'));
    await applyPostActions(padId, ing, actions, onStep);
    await persistVideoMeta(padId, ing);
    await persistThumbnail(padId, ing);
    return padId;
  };

  const updateQueueItem = (id: string, patch: Partial<QueueItem>) => {
    setQueue(q => q.map(it => (it.id === id ? { ...it, ...patch } : it)));
  };

  /* ── Build the queue from selected files + pasted URL lines, and show it. ── */
  const startQueue = () => {
    const urlLines = url.split('\n').map(s => s.trim()).filter(Boolean);
    const items: QueueItem[] = [
      ...files.map((f, i) => ({
        id: `f${i}`, source: { kind: 'file', file: f } as Source, label: f.name, status: 'pending' as const,
      })),
      ...urlLines.map((u, i) => ({
        id: `u${i}`, source: { kind: 'url', url: u } as Source, label: u, status: 'pending' as const,
      })),
    ];
    setQueue(items);
    setStep('queue');
  };

  /* ── Process the queue sequentially — one item at a time, matching the
   *    backend's whisper lock (concurrent transcriptions don't parallelize on
   *    CPU, they just contend). Each item gets its own pad. ── */
  const runQueue = async () => {
    setQueueRunning(true);
    for (const item of queue) {
      updateQueueItem(item.id, { status: 'running', message: t('addFromLink.ingesting') });
      try {
        const ing = await ingestOne(item.source);
        const padId = await processOne(ing, msg => updateQueueItem(item.id, { message: msg }));
        updateQueueItem(item.id, { status: 'done', message: undefined, padId });
      } catch (e) {
        updateQueueItem(item.id, { status: 'error', message: e instanceof Error ? e.message : String(e) });
      }
    }
    setQueueRunning(false);
  };

  const m = ingested?.metadata || {};
  const urlLineCount = url.split('\n').map(s => s.trim()).filter(Boolean).length;
  const totalSelected = files.length + urlLineCount;
  const queueDone = queue.length > 0 && queue.every(it => it.status === 'done' || it.status === 'error');

  return (
    <div className="addlink__backdrop" onClick={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="addlink__panel" role="dialog">
        <div className="addlink__header">
          <span className="addlink__title"><Link2 size={14} /> {t('sidebar.addFromLink')}</span>
          <button className="addlink__close" onClick={onClose}><X size={14} /></button>
        </div>

        {step === 'input' && (
          <div className="addlink__body">
            <label className="addlink__label">{t('addFromLink.linksLabel')}</label>
            <div className="addlink__url-row">
              <textarea
                className="addlink__input"
                placeholder={t('addFromLink.urlPlaceholder')}
                value={url}
                autoFocus
                onChange={e => setUrl(e.target.value)}
              />
            </div>
            <div className="addlink__or">{t('addFromLink.andOr')}</div>
            <button className="addlink__file-btn" onClick={() => fileRef.current?.click()}>
              {file && isMediaFile(file) ? <Mic size={14} /> : <FileText size={14} />}
              {files.length === 0 && t('addFromLink.chooseFiles')}
              {files.length === 1 && files[0]?.name}
              {files.length > 1 && t('addFromLink.filesSelected', { count: files.length })}
            </button>
            <input
              ref={fileRef} type="file" multiple accept="application/pdf,audio/*,video/*" style={{ display: 'none' }}
              onChange={e => { setFiles(Array.from(e.target.files || [])); }}
            />
            {files.some(isMediaFile) && (
              <div className="addlink__hint-row">{t('addFromLink.whisperHint')}</div>
            )}
            {totalSelected > 1 && (
              <div className="addlink__hint-row">{t('addFromLink.queueHint', { count: totalSelected })}</div>
            )}
            {error && <div className="addlink__error"><AlertCircle size={12} /> {error}</div>}
            <div className="addlink__footer">
              <button
                className="addlink__primary"
                disabled={loading || totalSelected === 0}
                onClick={() => (totalSelected > 1 ? startQueue() : ingest())}
              >
                {loading
                  ? <><Loader2 size={14} className="addlink__spin" /> {file && isMediaFile(file) ? t('addFromLink.transcribing') : t('addFromLink.analyzing')}</>
                  : <>{t('addFromLink.analyze')}{totalSelected > 1 ? ` (${totalSelected})` : ''}</>}
              </button>
            </div>
          </div>
        )}

        {step === 'preview' && ingested && (
          <div className="addlink__body">
            <div className="addlink__preview">
              <div className="addlink__preview-type">{SOURCE_ICON[ingested.source_type]} {ingested.source_type}</div>
              <div className="addlink__preview-title">{ingested.title}</div>
              <div className="addlink__preview-meta">
                {m.author && <span><User size={12} aria-hidden="true" /> {m.author}</span>}
                {m.upload_date && <span><CalendarDays size={12} aria-hidden="true" /> {fmtDate(m.upload_date)}</span>}
                {ingested.source_type === 'youtube' && <span>{m.has_transcript ? t('addFromLink.transcriptOk') : t('addFromLink.noSubtitles')}</span>}
                {(ingested.source_type === 'media' || ingested.source_type === 'audio') && m.language && <span><Globe size={12} aria-hidden="true" /> {m.language}</span>}
                {ingested.source_type === 'audio' && typeof m.duration === 'number' && <span><Headphones size={12} aria-hidden="true" /> {Math.round(m.duration / 60)} min</span>}
                <span>{t('addFromLink.characters', { count: Math.round(ingested.markdown.length / 1000) })}</span>
              </div>
              <div className="addlink__preview-snippet">{ingested.markdown.slice(0, 240)}…</div>
              {duplicate && (
                <div className="addlink__duplicate" role="alert">
                  <span>{t('addFromLink.duplicateWarning', { title: duplicate.display_name })}</span>
                  <button
                    className="addlink__ghost"
                    onClick={() => { onCreated(duplicate.pad_id); onClose(); }}
                  >
                    {t('addFromLink.openExisting')}
                  </button>
                  <button className="addlink__ghost" onClick={() => setDuplicate(null)}>
                    {t('addFromLink.ingestAnyway')}
                  </button>
                </div>
              )}
              {ingested.source_type === 'youtube' && (
                <button className="addlink__whisper" disabled={transcribing} onClick={transcribe}>
                  {transcribing
                    ? <><Loader2 size={13} className="addlink__spin" /> {t('addFromLink.localTranscribing')}</>
                    : <><Mic size={13} /> {m.has_transcript
                        ? t('addFromLink.forceWhisper')
                        : t('addFromLink.transcribeVideo')}</>}
                </button>
              )}
            </div>

            <IngestSuggestions
              title={ingested.title}
              markdown={ingested.markdown}
              lang={lang}
              onChange={onSelectionChange}
            />

            <label className="addlink__label">{t('addFromLink.summaryLength')}</label>
            <div className="addlink__seg">
              <button className={`addlink__seg-btn${length === 'short' ? ' addlink__seg-btn--on' : ''}`} onClick={() => setLength('short')}>{t('addFromLink.short')}</button>
              <button className={`addlink__seg-btn${length === 'long' ? ' addlink__seg-btn--on' : ''}`} onClick={() => setLength('long')}>{t('addFromLink.detailed')}</button>
            </div>

            {/* Speaker diarization: only shown when pyannote + HF_TOKEN are
                set up server-side. Hidden entirely otherwise — no point
                offering a checkbox the user can't tick meaningfully. */}
            {diarizeAvailable?.on && (
              <>
                <label className="addlink__label">{t('addFromLink.speakers')}</label>
                <label className={`addlink__action${diarize ? ' addlink__action--on' : ''}`}>
                  <input type="checkbox" checked={diarize} onChange={e => setDiarize(e.target.checked)} />
                  {t('addFromLink.detectSpeakers')}
                </label>
              </>
            )}

            <label className="addlink__label">{t('addFromLink.whatToDo')}</label>
            <div className="addlink__actions">
              {([
                ['summarize', t('addFromLink.actionSummarize')],
                ['extractinfo', t('addFromLink.actionKeyInfo')],
                ['links', t('addFromLink.actionLinks')],
                ['rag', t('addFromLink.actionRag')],
              ] as [ActionKey, string][]).map(([k, label]) => (
                <label key={k} className={`addlink__action${actions[k] ? ' addlink__action--on' : ''}`}>
                  <input type="checkbox" checked={actions[k]} onChange={() => toggle(k)} />
                  {label}
                </label>
              ))}
            </div>

            <label className="addlink__label">{t('addFromLink.destination')}</label>
            <Select className="addlink__select" value={target} onChange={setTarget} aria-label={t('addFromLink.destination')} options={[
              { value: 'new', label: t('addFromLink.newPad') },
              ...tabs.filter(tab => tab.padType === 'document').map(tab => ({ value: tab.id, label: t('addFromLink.addTo', { title: tab.title }) })),
            ]} />

            {error && <div className="addlink__error"><AlertCircle size={12} /> {error}</div>}
            <div className="addlink__footer">
              <button className="addlink__ghost" onClick={() => { setStep('input'); setIngested(null); }}>{t('addFromLink.back')}</button>
              <button className="addlink__primary" onClick={run}>
                <FilePlus2 size={14} /> {t('addFromLink.create')}
              </button>
            </div>
          </div>
        )}

        {step === 'queue' && (
          <div className="addlink__body">
            <label className="addlink__label">{t('addFromLink.queueLabel', { count: queue.length })}</label>
            <div className="addlink__queue">
              {queue.map(item => (
                <div key={item.id} className={`addlink__queue-item addlink__queue-item--${item.status}`}>
                  <span className="addlink__queue-icon">
                    {item.status === 'done' && <CheckCircle size={13} className="addlink__log-ok" />}
                    {item.status === 'error' && <XCircle size={13} className="addlink__queue-err" />}
                    {item.status === 'running' && <Loader2 size={13} className="addlink__spin" />}
                    {item.status === 'pending' && (item.source.kind === 'file' ? <FileText size={13} /> : <Link2 size={13} />)}
                  </span>
                  <span className="addlink__queue-label" title={item.label}>{item.label}</span>
                  {item.status === 'done' && item.padId && (
                    <button className="addlink__queue-open" onClick={() => onCreated(item.padId!)}>{t('addFromLink.open')}</button>
                  )}
                  {item.message && <span className="addlink__queue-msg">{item.message}</span>}
                </div>
              ))}
            </div>

            <label className="addlink__label">{t('addFromLink.summaryLength')}</label>
            <div className="addlink__seg">
              <button className={`addlink__seg-btn${length === 'short' ? ' addlink__seg-btn--on' : ''}`} onClick={() => setLength('short')} disabled={queueRunning}>{t('addFromLink.short')}</button>
              <button className={`addlink__seg-btn${length === 'long' ? ' addlink__seg-btn--on' : ''}`} onClick={() => setLength('long')} disabled={queueRunning}>{t('addFromLink.detailed')}</button>
            </div>

            <label className="addlink__label">{t('addFromLink.whatToDoEach')}</label>
            <div className="addlink__actions">
              {([
                ['summarize', t('addFromLink.actionSummarize')],
                ['extractinfo', t('addFromLink.actionKeyInfo')],
                ['links', t('addFromLink.actionLinks')],
                ['rag', t('addFromLink.actionRag')],
              ] as [ActionKey, string][]).map(([k, label]) => (
                <label key={k} className={`addlink__action${actions[k] ? ' addlink__action--on' : ''}`}>
                  <input type="checkbox" checked={actions[k]} disabled={queueRunning} onChange={() => toggle(k)} />
                  {label}
                </label>
              ))}
            </div>

            {error && <div className="addlink__error"><AlertCircle size={12} /> {error}</div>}
            <div className="addlink__footer">
              <button className="addlink__ghost" disabled={queueRunning} onClick={() => { setStep('input'); setQueue([]); }}>{t('addFromLink.back')}</button>
              {queueDone ? (
                <button className="addlink__primary" onClick={onClose}>{t('addFromLink.close')}</button>
              ) : (
                <button className="addlink__primary" disabled={queueRunning} onClick={runQueue}>
                  <PlayCircle size={14} /> {queueRunning ? t('addFromLink.queueRunning') : t('addFromLink.runQueue')}
                </button>
              )}
            </div>
          </div>
        )}

        {(step === 'processing' || step === 'done') && (
          <div className="addlink__body">
            <div className="addlink__logs">
              {logs.map((l, i) => (
                <div key={i} className="addlink__log">
                  {i === logs.length - 1 && step === 'processing'
                    ? <Loader2 size={12} className="addlink__spin" />
                    : <CheckCircle size={12} className="addlink__log-ok" />}
                  {l}
                </div>
              ))}
            </div>
            {step === 'done' && (
              <div className="addlink__footer">
                <span className="addlink__done-msg">{t('addFromLink.padCreated')}</span>
                <button className="addlink__primary" onClick={onClose}>{t('addFromLink.open')}</button>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
