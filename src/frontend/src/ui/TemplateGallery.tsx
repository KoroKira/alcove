import React, { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Search } from 'lucide-react';
import { CANVAS_TEMPLATES, type CanvasTemplate } from '../constants/templates';
import { DOCUMENT_TEMPLATES, type DocumentTemplate } from '../constants/documentTemplates';
import { loadUserTemplates, type UserDocTemplate } from '../constants/userTemplates';
import { Badge, Button, EmptyState, Input } from './primitives';
import { CanvasTemplatePreview, MarkdownTemplatePreview } from './TemplatePreview';
import './TemplateGallery.scss';

type Category = 'all' | 'canvas' | 'document' | 'mine';

interface Props {
  onCreateCanvasTemplate?: ((template: CanvasTemplate) => void) | undefined;
  onCreateDocumentTemplate?: ((template: DocumentTemplate) => void) | undefined;
  onCreateUserTemplate?: ((template: UserDocTemplate) => void) | undefined;
}

/**
 * Unified template gallery: canvas templates, document templates and
 * the user's own saved templates in one searchable place (Dashboard
 * "Templates" tab). Previously canvas templates lived here while
 * document templates hid in a separate dialog.
 */
const TemplateGallery: React.FC<Props> = ({
  onCreateCanvasTemplate, onCreateDocumentTemplate, onCreateUserTemplate,
}) => {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState<Category>('all');
  const [userTpls] = useState<UserDocTemplate[]>(loadUserTemplates);

  const q = query.trim().toLowerCase();
  const match = (...texts: string[]) => !q || texts.some(x => x.toLowerCase().includes(q));

  const canvas = useMemo(
    () => CANVAS_TEMPLATES.filter(tpl => match(t(tpl.titleKey), t(tpl.descKey), tpl.name)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [q, t],
  );
  const documents = useMemo(
    () => DOCUMENT_TEMPLATES.filter(tpl => match(t(tpl.titleKey), t(tpl.descKey))),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [q, t],
  );
  const mine = useMemo(
    () => userTpls.filter(tpl => match(tpl.title, tpl.content.slice(0, 200))),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [q, userTpls],
  );

  const sections: { id: Exclude<Category, 'all'>; labelKey: string; count: number; node: React.ReactNode }[] = [
    {
      id: 'canvas', labelKey: 'templates.galleryCanvas', count: canvas.length,
      node: (
        <div className="tpl-gallery__grid">
          {canvas.map(tpl => (
            <button key={tpl.id} className="tpl-gallery__card" onClick={() => onCreateCanvasTemplate?.(tpl)}>
              <CanvasTemplatePreview elements={tpl.elements} />
              <span className="tpl-gallery__name">{t(tpl.titleKey)}</span>
              <span className="tpl-gallery__desc">{t(tpl.descKey)}</span>
            </button>
          ))}
        </div>
      ),
    },
    {
      id: 'document', labelKey: 'templates.galleryDocument', count: documents.length,
      node: (
        <div className="tpl-gallery__grid">
          {documents.map(tpl => (
            <button key={tpl.id} className="tpl-gallery__card" onClick={() => onCreateDocumentTemplate?.(tpl)}>
              <MarkdownTemplatePreview content={tpl.content()} />
              <span className="tpl-gallery__name">{t(tpl.titleKey)}</span>
              <span className="tpl-gallery__desc">{t(tpl.descKey)}</span>
            </button>
          ))}
        </div>
      ),
    },
    {
      id: 'mine', labelKey: 'templates.galleryMine', count: mine.length,
      node: mine.length > 0 ? (
        <div className="tpl-gallery__grid">
          {mine.map(tpl => (
            <button key={tpl.id} className="tpl-gallery__card" onClick={() => onCreateUserTemplate?.(tpl)}>
              <MarkdownTemplatePreview content={tpl.content} />
              <span className="tpl-gallery__name">{tpl.title}</span>
              <span className="tpl-gallery__desc">{tpl.createdAt.slice(0, 10)}</span>
            </button>
          ))}
        </div>
      ) : (
        <p className="tpl-gallery__hint">{t('templates.galleryMineEmpty')}</p>
      ),
    },
  ];

  const visible = sections.filter(s => category === 'all' || s.id === category);
  const totalVisible = visible.reduce((n, s) => n + s.count, 0);
  const categories: { id: Category; labelKey: string }[] = [
    { id: 'all', labelKey: 'templates.galleryAll' },
    { id: 'canvas', labelKey: 'templates.galleryCanvas' },
    { id: 'document', labelKey: 'templates.galleryDocument' },
    { id: 'mine', labelKey: 'templates.galleryMine' },
  ];

  return (
    <div className="tpl-gallery">
      <div className="tpl-gallery__toolbar">
        <div className="tpl-gallery__search">
          <Search size={14} aria-hidden="true" />
          <Input
            value={query}
            onChange={e => setQuery(e.target.value)}
            placeholder={t('templates.gallerySearch')}
            aria-label={t('templates.gallerySearch')}
          />
        </div>
        <div className="tpl-gallery__filters" role="tablist" aria-label={t('templates.galleryFilterLabel')}>
          {categories.map(c => (
            <Button
              key={c.id}
              variant="ghost"
              size="sm"
              role="tab"
              aria-selected={category === c.id}
              className={`tpl-gallery__chip ${category === c.id ? 'active' : ''}`}
              onClick={() => setCategory(c.id)}
            >
              {t(c.labelKey)}
            </Button>
          ))}
        </div>
      </div>

      {totalVisible === 0 && category !== 'mine' ? (
        <EmptyState title={t('templates.galleryNoResults')} />
      ) : (
        visible.map(section => (
          <section key={section.id} className="tpl-gallery__section">
            <h3 className="tpl-gallery__section-title">
              {t(section.labelKey)} <Badge>{section.count}</Badge>
            </h3>
            {section.node}
          </section>
        ))
      )}
    </div>
  );
};

export default TemplateGallery;
