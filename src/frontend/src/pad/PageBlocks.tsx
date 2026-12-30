import { useEffect, useLayoutEffect, useState, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { apiFetch } from '../api/client';

interface Result {
  pages: { id: string; title: string }[];
  has_more: boolean;
}

interface Props {
  padId: string;
  onSelectPad: ((id: string) => void) | undefined;
}

export const validPageTag = (tag: string) => /^[\p{L}\p{M}\p{N}_ .-]{1,50}$/u.test(tag);

function PageList({ padId, onSelectPad, tag }: Props & { tag: string }) {
  const { t } = useTranslation();
  const [page, setPage] = useState(0);
  const [result, setResult] = useState<Result | null | 'error'>(null);
  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ pad_id: padId, page: String(page) });
    if (tag) params.set('tag', tag);
    apiFetch(`/api/templates/pages?${params}`, { signal: controller.signal, cache: 'no-store' })
      .then(response => {
        if (!response.ok) throw new Error();
        return response.json();
      })
      .then(data => { if (!controller.signal.aborted) setResult(data); })
      .catch(() => { if (!controller.signal.aborted) setResult('error'); });
    return () => controller.abort();
  }, [padId, tag, page]);
  const move = (delta: number) => {
    setResult(null);
    setPage(page + delta);
  };
  return <section className="page-block" aria-live="polite">
    <strong>{tag ? `#${tag}` : t('documentPad.recentPages')}</strong>
    {!result ? t('editor.loading') : result === 'error' ? t('documentPad.pagesFailed') : <>
      {!result.pages.length && t('documentPad.pagesEmpty')}
      {result.pages.map(item => <button key={item.id} type="button"
        onClick={() => onSelectPad?.(item.id)}>{item.title}</button>)}
      {(page > 0 || result.has_more) && <div>
        <button type="button" disabled={!page} onClick={() => move(-1)}>{t('listenQueue.previous')}</button>
        <button type="button" disabled={!result.has_more} onClick={() => move(1)}>{t('listenQueue.next')}</button>
      </div>}
    </>}
  </section>;
}

// Mount only in the live preview. Never serialize resolved titles in Markdown.
export function PageBlocks({ preview, html, ...props }: Props & {
  preview: RefObject<HTMLDivElement | null>; html: string;
}) {
  const [slots, setSlots] = useState<{ target: HTMLElement; tag: string }[]>([]);
  useLayoutEffect(() => {
    if (!html.includes('language-pages')) {
      setSlots(old => old.length ? [] : old);
      return;
    }
    const slots: { target: HTMLElement; tag: string; source: HTMLElement }[] = [];
    for (const code of preview.current?.querySelectorAll('pre > code.language-pages') ?? []) {
      const value = code.textContent?.trim() ?? '';
      const tag = value.startsWith('#') ? value.slice(1).trim() : '';
      if (value !== 'recent' && !validPageTag(tag)) continue;
      const target = document.createElement('div');
      const source = code.parentElement!;
      source.replaceWith(target);
      slots.push({ target, tag, source });
      if (slots.length === 4) break;
    }
    setSlots(slots);
    return () => {
      // Restore the source if React reuses the same preview during remount.
      for (const { target, source } of slots) target.replaceWith(source);
    };
  }, [html, preview]);
  return slots.map(({ target, tag }, i) => createPortal(
    <PageList {...props} tag={tag} key={props.padId} />, target, String(i),
  ));
}
