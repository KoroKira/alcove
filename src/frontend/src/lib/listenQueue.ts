import { api } from '../api/client';
import { getTTSProgress, getTTSState, localVoice, onTTSStateChange, pauseTTS, resumeTTS, setTTSRate, speak, stopTTS } from './tts';

export const LIMIT = 50;
export const RATES = [0.75, 1, 1.25, 1.5];
type Source = 'document' | 'summary';
type Meta = Record<string, { title: string; summary: boolean }>;
type Cursor = { items: string[]; current: string; offset: number; rate: number };
const idOf = (item: string) => item.split(':')[0]!;
const endpoint = '/api/pad/listen';

function restore(key: string): Cursor {
  const empty = { items: [], current: '', offset: 0, rate: 1 };
  try {
    const raw = localStorage.getItem(key);
    if (!raw || raw.length > 4096) return empty;
    const saved = JSON.parse(raw);
    const items: string[] = [...new Set<string>(saved.items.slice(0, LIMIT).filter(
      (v: unknown) => typeof v === 'string' && /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}:(document|summary)$/.test(v),
    ))];
    return {
      items, current: items.includes(saved.current) ? saved.current : items[0] ?? '',
      offset: Number.isSafeInteger(saved.offset) && saved.offset >= 0 ? saved.offset : 0,
      rate: RATES.includes(saved.rate) ? saved.rate : 1,
    };
  } catch { return empty; }
}

// The persisted cursor contains only references. Recheck ownership both
// before displaying any title and at each playback transition.
export class ListenQueue {
  private key: string;
  cursor: Cursor;
  meta: Meta = {};
  active = false;
  loading = false;
  message = '';
  total = 0;
  private request = 0;
  private display = 0;
  private unsubscribe?: () => void;

  constructor(user: string, private changed: () => void) {
    this.key = 'alcove.listen.' + user;
    this.cursor = restore(this.key);
  }

  connect() {
    this.unsubscribe = onTTSStateChange((state, p) => {
      if (!this.active) return;
      if (state === 'idle') this.active = false;
      else {
        this.cursor.offset = p.chunk - 1;
        this.total = p.total;
        this.cursor.rate = p.rate;
      }
      this.save();
    });
    return () => {
      ++this.display;
      this.unsubscribe?.();
      this.stop();
    };
  }

  private save() {
    try { localStorage.setItem(this.key, JSON.stringify(this.cursor)); }
    catch { this.message = 'storage'; }
    this.changed();
  }

  async open(pad: string) {
    const token = ++this.display;
    this.meta = {};
    if (!this.active) this.message = '';
    this.changed();
    try {
      const ids = [...new Set([pad, ...this.cursor.items.map(idOf)])];
      const meta = await api.post<Meta>(endpoint, { body: { ids } });
      if (token !== this.display) return;
      this.meta = meta;
      for (const item of [...this.cursor.items]) {
        if (!this.available(item)) this.remove(item);
      }
      this.save();
    } catch {
      if (token === this.display) { this.message = 'error'; this.changed(); }
    }
  }

  available(item: string) {
    const pad = this.meta[idOf(item)];
    return pad && (!item.endsWith(':summary') || pad.summary);
  }

  title(item: string) { return this.meta[idOf(item)]?.title; }

  add(pad: string, source: Source) {
    const item = pad + ':' + source;
    const { items } = this.cursor;
    if (items.length >= LIMIT) { this.message = 'full'; this.changed(); return; }
    if (!this.available(item) || items.includes(item)) return;
    items.push(item);
    this.cursor.current ||= item;
    this.save();
  }

  move(index: number, delta: number) {
    const { items } = this.cursor;
    if (!items[index] || !items[index + delta]) return;
    items.splice(index + delta, 0, ...items.splice(index, 1));
    this.save();
  }

  remove(item: string) {
    const c = this.cursor;
    const index = c.items.indexOf(item);
    if (index < 0) return;
    c.items.splice(index, 1);
    if (c.current === item) {
      this.stop();
      c.current = c.items[index] ?? c.items[0] ?? '';
      c.offset = 0;
    }
    this.message = '';
    this.save();
  }

  stop() {
    ++this.request;
    this.loading = false;
    if (this.active) stopTTS();
    this.active = false;
    this.changed();
  }

  speed(rate: number) {
    this.cursor.rate = rate;
    if (this.active) setTTSRate(rate);
    this.save();
  }

  toggle(lang: string) {
    if (!this.active) return this.play(this.cursor.current, lang);
    if (getTTSState() === 'playing') pauseTTS();
    else resumeTTS();
  }

  async play(item: string, lang: string): Promise<void> {
    const c = this.cursor;
    if (!c.items.includes(item)) return;
    this.stop();
    if (getTTSState() !== 'idle') stopTTS();
    if (item !== c.current) c.offset = 0;
    c.current = item;
    this.loading = true;
    this.message = '';
    this.save();
    const token = this.request;
    const id = idOf(item);
    const next = () => c.items[c.items.indexOf(item) + 1];
    try {
      const data = await api.post<Record<string, { text: string; truncated: boolean }>>(endpoint,
        { body: { ids: [id], source: item.split(':')[1] } });
      if (token !== this.request) return;
      this.loading = false;
      const result = data[id];
      if (!result) {
        const following = next();
        this.remove(item);
        if (following) return this.play(following, lang);
        return;
      }
      if (!localVoice(lang)) { this.message = 'voice'; this.changed(); return; }
      if (getTTSState() !== 'idle') { this.changed(); return; }
      setTTSRate(c.rate);
      const error = () => { this.message = 'error'; this.changed(); };
      const started = speak(result.text, lang, {
        start: c.offset, error,
        done: () => {
          c.offset = 0;
          const following = next();
          if (following) void this.play(following, lang);
          else { c.current = c.items[0] ?? ''; this.save(); }
        },
      });
      if (!started) { error(); return; }
      this.active = true;
      this.message = result.truncated ? 'truncated' : '';
      // Capture the first progress notification after speak cancels prior audio.
      this.total = getTTSProgress().total;
      c.offset = getTTSProgress().chunk - 1;
      this.save();
    } catch {
      if (token !== this.request) return;
      this.loading = false;
      this.message = 'error';
      this.changed();
    }
  }
}
