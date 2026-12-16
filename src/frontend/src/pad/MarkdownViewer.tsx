import React, { useState, useEffect, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { marked } from 'marked';
import { sanitizeMarkdownHtml } from '../lib/markdownSanitize';
import type { NonDeleted, ExcalidrawEmbeddableElement } from '@atyrode/excalidraw/element/types';
import type { ExcalidrawImperativeAPI } from '@atyrode/excalidraw/types';
import { Pencil } from 'lucide-react';
import './MarkdownViewer.scss';

interface MarkdownViewerProps {
  element: NonDeleted<ExcalidrawEmbeddableElement>;
  excalidrawAPI?: ExcalidrawImperativeAPI | undefined;
}

const toRawUrl = (url: string): string => {
  // Convert github.com blob URLs to raw.githubusercontent.com
  return url
    .replace('https://github.com/', 'https://raw.githubusercontent.com/')
    .replace('/blob/', '/');
};

const saveSource = (element: NonDeleted<ExcalidrawEmbeddableElement>, excalidrawAPI: ExcalidrawImperativeAPI | undefined, source: string) => {
  if (!excalidrawAPI) return;
  const elements = excalidrawAPI.getSceneElementsIncludingDeleted().map(el =>
    el.id === element.id ? { ...el, customData: { ...el.customData, markdownSource: source } } : el
  );
  excalidrawAPI.updateScene({ elements });
};

export const MarkdownViewer: React.FC<MarkdownViewerProps> = ({ element, excalidrawAPI }) => {
  const { t } = useTranslation();
  const [source, setSource] = useState<string>(element.customData?.markdownSource || '');
  const [html, setHtml] = useState<string>('');
  const [editing, setEditing] = useState(!element.customData?.markdownSource);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const render = useCallback(async (src: string) => {
    if (!src.trim()) { setHtml(''); return; }
    setLoading(true);
    setError(null);
    try {
      let content = src;
      if (src.startsWith('http')) {
        const res = await fetch(toRawUrl(src));
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        content = await res.text();
      }
      const rawHtml = await marked.parse(content);
      setHtml(sanitizeMarkdownHtml(rawHtml));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!editing && source) render(source);
  }, [editing, source, render]);

  const handleApply = () => {
    saveSource(element, excalidrawAPI, source);
    setEditing(false);
  };

  if (editing) {
    return (
      <div className="md-viewer md-viewer--edit">
        <textarea
          className="md-viewer__input"
          value={source}
          onChange={e => setSource(e.target.value)}
          placeholder={t('markdownViewer.placeholder')}
          autoFocus
        />
        <div className="md-viewer__toolbar">
          <button className="md-viewer__btn md-viewer__btn--primary" onClick={handleApply}>{t('markdownViewer.show')}</button>
          {element.customData?.markdownSource && (
            <button className="md-viewer__btn" onClick={() => setEditing(false)}>{t('common.cancel')}</button>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="md-viewer md-viewer--render">
      {loading && <div className="md-viewer__loading">{t('common.loading')}</div>}
      {error && <div className="md-viewer__error">{t('common.errorPrefix', { message: error })}</div>}
      {!loading && !error && (
        <div
          className="md-viewer__content"
          dangerouslySetInnerHTML={{ __html: html }}
        />
      )}
      <button className="md-viewer__edit-btn" onClick={() => setEditing(true)} title={t('markdownViewer.editSource')} aria-label={t('markdownViewer.editSource')}><Pencil size={13} /></button>
    </div>
  );
};

export default MarkdownViewer;
