import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { apiFetch } from '../api/client';

type Anchor = { block: number; fraction: number };
type Position = Anchor & { book: string; size?: number };
type Chapter = { section: string; text: string };
const start = { block: 0, fraction: 0 };

// Binary search avoids measuring every block of a long preview on scroll.
export function anchorAt(el: HTMLElement): Anchor {
  const top = el.getBoundingClientRect().top;
  if (!el.children.length || el.scrollTop <= 0) return start;
  let lo = 0, hi = el.children.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (el.children[mid]!.getBoundingClientRect().bottom <= top) lo = mid + 1;
    else hi = mid;
  }
  const block = Math.min(lo, el.children.length - 1);
  const rect = el.children[block]!.getBoundingClientRect();
  return { block, fraction: Math.min(1, Math.max(0, (top - rect.top) / (rect.height || 1))) };
}

export function restore(el: HTMLElement, { block, fraction }: Anchor) {
  const child = el.children[block];
  if (!child || (!block && !fraction)) { el.scrollTop = 0; return; }
  // Force layout only for the target. Offscreen blocks use an estimated
  // height until visible, which otherwise corrupts long-chapter offsets.
  const target = child as HTMLElement;
  const previous = target.style.contentVisibility;
  target.style.contentVisibility = 'visible';
  const rect = child.getBoundingClientRect();
  el.scrollTop += rect.top - el.getBoundingClientRect().top + fraction * rect.height;
  target.style.contentVisibility = previous;
}

async function read(url: string, signal: AbortSignal) {
  const response = await apiFetch(url, { signal, cache: 'no-store' });
  if (!response.ok) throw new Error();
  return response.json();
}

export function Reader({ padId, preview, hasBooks, attach }: {
  padId: string; preview: RefObject<HTMLDivElement | null>; hasBooks: boolean;
  attach?: ((link: string) => boolean) | undefined;
}) {
  const { t } = useTranslation();
  const url = '/api/pad/' + padId + '/reader';
  const [books, setBooks] = useState<{ key: string; name: string }[]>([]);
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [book, setBook] = useState('');
  const [size, setSize] = useState(16);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState('');
  const epub = useRef<HTMLDivElement>(null);
  const anchor = useRef<Anchor>(start);
  const pending = useRef<Position | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const writing = useRef(false);

  async function flush() {
    clearTimeout(timer.current);
    const value = pending.current;
    if (!value || writing.current) return;
    pending.current = null;
    writing.current = true;
    try {
      const response = await apiFetch(url, { method: 'PUT', keepalive: true, timeoutMs: 8000,
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) });
      if (!response.ok) throw new Error();
    } catch {
      setError('reader.syncError');
    } finally {
      writing.current = false;
      if (pending.current) void flush();
    }
  }

  function save(position: Position) {
    pending.current = { ...pending.current, ...position };
    clearTimeout(timer.current);
    timer.current = setTimeout(flush, 700);
  }

  useEffect(() => {
    const controller = new AbortController();
    read(url, controller.signal).then((value: Position) => {
      if (controller.signal.aborted) return;
      anchor.current = { block: value.block ?? 0, fraction: value.fraction ?? 0 };
      setSize(value.size ?? 16);
      setBook(value.book || '');
      setReady(true);
    }).catch(() => { if (!controller.signal.aborted) setError('reader.syncError'); });
    window.addEventListener('pagehide', flush);
    return () => {
      controller.abort();
      window.removeEventListener('pagehide', flush);
      flush();
    };
  }, [url]);

  useEffect(() => {
    if (!hasBooks) { setBooks([]); return; }
    const controller = new AbortController();
    read(url + '/epub', controller.signal).then(rows => {
      if (!controller.signal.aborted) setBooks(rows);
    }).catch(() => {
      if (!controller.signal.aborted) setError('reader.bookError');
    });
    return () => controller.abort();
  }, [url, hasBooks]);

  useEffect(() => {
    if (!book) return;
    const controller = new AbortController();
    read(url + '/epub?book=' + book, controller.signal).then((rows: Chapter[]) => {
      if (!rows.length) throw new Error();
      if (!controller.signal.aborted) setChapters(rows);
    }).catch(() => {
      if (controller.signal.aborted) return;
      anchor.current = start;
      setBook('');
      setError('reader.bookError');
    });
    return () => controller.abort();
  }, [url, book]);

  useLayoutEffect(() => {
    const doc = preview.current;
    const el = book ? epub.current : doc;
    if (!doc || !el || !ready || (book && !chapters.length)) return;
    doc.style.display = book ? 'none' : '';
    el.style.fontSize = size + 'px';
    restore(el, anchor.current);
    const scroll = () => {
      anchor.current = anchorAt(el);
      save({ ...anchor.current, book });
    };
    el.addEventListener('scroll', scroll);
    return () => {
      el.removeEventListener('scroll', scroll);
      doc.style.display = '';
    };
  }, [ready, book, chapters, size, preview]);

  function selectBook(key: string) {
    setError('');
    anchor.current = start;
    setChapters([]);
    setBook(key);
    save({ ...start, book: key });
  }

  return <>
    <div className="pad-reader">
      {(books.length > 0 || book) && <select aria-label={t('reader.source')} value={book} disabled={!ready}
        onChange={event => selectBook(event.target.value)}>
        <option value="">{t('reader.document')}</option>
        {books.map(b => <option key={b.key} value={b.key}>{b.name}</option>)}
      </select>}
      {[-2, 2].map(delta => <button key={delta} type="button" disabled={!ready || size + delta < 14 || size + delta > 28}
        aria-label={t(delta < 0 ? 'reader.smaller' : 'reader.larger')} onClick={() => {
          const el = book ? epub.current : preview.current;
          if (el) anchor.current = anchorAt(el);
          setSize(size + delta);
          save({ ...anchor.current, book, size: size + delta });
        }}>{delta < 0 ? 'A−' : 'A+'}</button>)}
      <button type="button" disabled={!ready} onClick={() => {
        anchor.current = start;
        const el = book ? epub.current : preview.current;
        if (el) el.scrollTop = 0;
        save({ ...start, book });
        flush();
      }}>{t('reader.reset')}</button>
      {attach && <label>+ EPUB<input type="file" accept=".epub,application/epub+zip" onChange={event => {
        const file = event.target.files?.[0];
        event.target.value = '';
        if (!file) return;
        if (file.size > 1_490_000) { setError('reader.tooLarge'); return; }
        const reader = new FileReader();
        reader.onerror = () => setError('reader.bookError');
        reader.onload = () => {
          const name = file.name.replace(/[^\p{L}\p{N} ._-]/gu, '_').slice(0, 180);
          const data = String(reader.result).split(',')[1];
          setError(attach('\n\n[' + name + '](data:application/epub+zip;base64,' + data + ')\n') ? '' : 'reader.tooLarge');
        };
        reader.readAsDataURL(file);
      }} /></label>}
      {error && <span role="alert">{t(error)}</span>}
    </div>
    {book && chapters.length > 0 && <div ref={epub} className="document-pad__preview pad-reader-book">
      {chapters.map(row => <section key={row.section}><h2>{row.section}</h2><p>{row.text}</p></section>)}
    </div>}
  </>;
}
