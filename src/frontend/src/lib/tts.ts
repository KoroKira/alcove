/**
 * Text-to-speech via the browser's built-in Web Speech API (chantier #13,
 * Recall's per-card "Listen" button). Free, no server round-trip, no extra
 * dependency. Quality is voice-dependent (varies by OS/browser) but that
 * trade-off is explicitly accepted over the paid alternative (edge-tts).
 *
 * Listen Mode (lot D): long pads are split into sentence-sized chunks and
 * queued one utterance at a time. A single giant utterance is unreliable —
 * Chrome silently stops after ~15 s / a few hundred characters — so chunking
 * is what makes listening to a full summary actually finish. Playback rate
 * and chunk progress are exposed for sober controls (pause/resume/stop,
 * 0.75x-1.5x). One thing reads at a time across the whole app.
 */

export type TTSState = 'idle' | 'playing' | 'paused';

export interface TTSProgress {
  /** 1-based chunk currently spoken, 0 when idle. */
  chunk: number;
  total: number;
  rate: number;
}

type Listener = (state: TTSState, progress: TTSProgress) => void;
const listeners = new Set<Listener>();
let currentState: TTSState = 'idle';
let chunks: string[] = [];
let chunkIndex = 0;
let currentLang = 'fr';
let rate = 1;
let pinnedVoice: SpeechSynthesisVoice | undefined;

export function localVoice(lang: string) {
  if (!isTTSSupported()) return undefined;
  return window.speechSynthesis.getVoices().find(v =>
    v.localService && v.lang.toLowerCase().startsWith(lang.slice(0, 2).toLowerCase()));
}

function progress(): TTSProgress {
  return { chunk: currentState === 'idle' ? 0 : chunkIndex + 1, total: chunks.length, rate };
}

function notify() {
  const p = progress();
  listeners.forEach(l => l(currentState, p));
}

function setState(s: TTSState) {
  currentState = s;
  notify();
}

export function getTTSState(): TTSState {
  return currentState;
}

export function getTTSProgress(): TTSProgress {
  return progress();
}

export function onTTSStateChange(listener: Listener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function isTTSSupported(): boolean {
  return typeof window !== 'undefined' && 'speechSynthesis' in window;
}

/** Strip what should never be read aloud: markdown syntax, [MM:SS]
 * transcript anchors, wikilink brackets, URLs. */
export function cleanForSpeech(text: string): string {
  return text
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/\[\d{1,2}:\d{2}(?::\d{2})?\]/g, ' ')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
    .replace(/\[\[(?:[^\]|]+\|)?([^\]]+)\]\]/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/https?:\/\/\S+/g, ' ')
    .replace(/^[#>\-*+\s]+/gm, '')
    .replace(/[*_`~]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

/** Sentence-sized chunks (<= ~180 chars), hard-splitting overlong sentences
 * so no utterance hits the browser's silent-stop limit. */
export function chunkForSpeech(text: string, maxLen = 180): string[] {
  const clean = cleanForSpeech(text);
  if (!clean) return [];
  const sentences = clean.match(/[^.!?…]+[.!?…]+["»)]?\s*|[^.!?…]+$/g) ?? [clean];
  const out: string[] = [];
  let buf = '';
  const flush = () => { if (buf.trim()) out.push(buf.trim()); buf = ''; };
  for (const raw of sentences) {
    let sentence = raw.trim();
    while (sentence.length > maxLen) {
      const cut = Math.max(sentence.lastIndexOf(', ', maxLen), sentence.lastIndexOf(' ', maxLen));
      const at = cut > 40 ? cut + 1 : maxLen;
      flush();
      out.push(sentence.slice(0, at).trim());
      sentence = sentence.slice(at).trim();
    }
    if (buf && buf.length + sentence.length + 1 > maxLen) flush();
    buf = buf ? `${buf} ${sentence}` : sentence;
  }
  flush();
  return out.filter(Boolean);
}

function pickVoice(lang: string): SpeechSynthesisVoice | undefined {
  const voices = window.speechSynthesis.getVoices();
  const prefix = lang.slice(0, 2);
  const matching = voices.filter(v => v.lang.toLowerCase().startsWith(prefix));
  return matching.find(v => v.localService) ?? matching[0] ?? voices[0];
}

function speakChunk(index: number): void {
  const text = chunks[index];
  if (text === undefined) {
    chunks = [];
    chunkIndex = 0;
    setState('idle');
    return;
  }
  chunkIndex = index;
  const utterance = new SpeechSynthesisUtterance(text);
  utterance.lang = ({ fr: 'fr-FR', en: 'en-US', de: 'de-DE', es: 'es-ES', zh: 'zh-CN' } as Record<string, string>)[currentLang.slice(0, 2)] ?? 'fr-FR';
  const voice = pinnedVoice ?? pickVoice(utterance.lang);
  if (voice) utterance.voice = voice;
  utterance.rate = rate;
  utterance.onstart = () => setState('playing');
  const advance = () => {
    if (chunks[index] === text && currentState !== 'idle') speakChunk(index + 1);
  };
  utterance.onend = advance;
  utterance.onerror = advance;
  window.speechSynthesis.speak(utterance);
  notify();
}

/** Start reading `text` aloud. Cancels any utterance already in progress. */
export function speak(text: string, lang = 'fr', voice?: SpeechSynthesisVoice): void {
  if (!isTTSSupported()) return;
  const next = chunkForSpeech(text);
  if (!next.length) return;
  window.speechSynthesis.cancel();
  pinnedVoice = voice;
  chunks = next;
  currentLang = lang;
  setState('playing');
  speakChunk(0);
}

export function pauseTTS(): void {
  if (!isTTSSupported() || currentState !== 'playing') return;
  window.speechSynthesis.pause();
  setState('paused');
}

export function resumeTTS(): void {
  if (!isTTSSupported() || currentState !== 'paused') return;
  window.speechSynthesis.resume();
  setState('playing');
}

export function stopTTS(): void {
  if (!isTTSSupported()) return;
  chunks = [];
  chunkIndex = 0;
  window.speechSynthesis.cancel();
  setState('idle');
}

/** Change playback rate, restarting the current chunk so the change is
 * audible immediately instead of at some unknown later sentence. */
export function setTTSRate(next: number): void {
  rate = Math.min(2, Math.max(0.5, next));
  if (!isTTSSupported() || currentState === 'idle' || !chunks.length) {
    notify();
    return;
  }
  const wasPaused = currentState === 'paused';
  const index = chunkIndex;
  window.speechSynthesis.cancel();
  setState('playing');
  speakChunk(index);
  if (wasPaused) pauseTTS();
}
