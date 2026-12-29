import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Search } from 'lucide-react';
import { CANVAS_TEMPLATES, type CanvasTemplate } from '../constants/templates';
import { DOCUMENT_TEMPLATES, type DocumentTemplate } from '../constants/documentTemplates';
import { loadUserTemplates, type UserDocTemplate } from '../constants/userTemplates';
import { Badge, Button, EmptyState, Input } from './primitives';
import { tabListKeyDown } from '../hooks/useTabListKeyboard';
import { api } from '../api/client';
import { browserTimeZone } from '../lib/timezone';
import { CanvasTemplatePreview, MarkdownTemplatePreview } from './TemplatePreview';
import './TemplateGallery.scss';

type Category = 'all' | 'starter' | 'canvas' | 'document' | 'mine';

/** A named placeholder the starter's content uses (issue #469): declared
 * in the template JSON, or discovered in its content with label = name. */
export interface StarterTemplateVariable {
  name: string;
  label: string;
  required: boolean;
  default: string;
  placeholder: string;
}

/** Starter pad from GET /api/templates (issue #57): plain-data template
 * cloned server-side into a private pad owned by the user. */
export interface StarterTemplate {
  id: string;
  category: string;
  pad_type: string;
  title: string;
  description: string;
  tags: string[];
  preview: string[];
  flashcard_count: number;
  variables?: StarterTemplateVariable[];
}

/** Options for a starter clone with a title and/or named variables
 * filled in (issue #469); omitted entirely for a plain one-click clone. */
export interface CloneStarterOptions {
  title?: string;
  variables?: Record<string, string>;
}

interface Props {
  onCreateCanvasTemplate?: ((template: CanvasTemplate) => void) | undefined;
  onCreateDocumentTemplate?: ((template: DocumentTemplate) => void) | undefined;
  onCreateUserTemplate?: ((template: UserDocTemplate) => void) | undefined;
  onCloneStarterTemplate?:
    | ((template: StarterTemplate, options?: CloneStarterOptions) => Promise<void>)
    | undefined;
}

/**
 * Unified template gallery: starter pads (#57, cloned server-side),
 * canvas templates, document templates and the user's own saved
 * templates in one searchable place (Dashboard "Templates" tab).
 */
const TemplateGallery: React.FC<Props> = ({
  onCreateCanvasTemplate, onCreateDocumentTemplate, onCreateUserTemplate, onCloneStarterTemplate,
}) => {
  const { t, i18n } = useTranslation();
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState<Category>('all');
  const [userTpls] = useState<UserDocTemplate[]>(loadUserTemplates);
  const [starters, setStarters] = useState<StarterTemplate[]>([]);
  const [startersError, setStartersError] = useState(false);
  const [cloningId, setCloningId] = useState<string | null>(null);
  const [cloneError, setCloneError] = useState(false);
  const [openFormId, setOpenFormId] = useState<string | null>(null);
  const [formTitle, setFormTitle] = useState('');
  const [formValues, setFormValues] = useState<Record<string, string>>({});
  const [formMissing, setFormMissing] = useState<Set<string>>(new Set());
  const firstFieldRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let cancelled = false;
    // timezone: preview {{date}}/{{heure}} in the user's local time,
    // the same clock the clone will stamp into the pad (#469).
    const tz = browserTimeZone();
    api.get<{ templates: StarterTemplate[] }>(
      `/api/templates?locale=${encodeURIComponent(i18n.language)}` +
        (tz ? `&timezone=${encodeURIComponent(tz)}` : ''),
    ).then(body => {
      if (!cancelled) setStarters(body.templates ?? []);
    }).catch(() => {
      if (!cancelled) setStartersError(true);
    });
    return () => { cancelled = true; };
  }, [i18n.language]);

  const cloneStarter = async (tpl: StarterTemplate, options?: CloneStarterOptions) => {
    if (cloningId) return;
    setCloningId(tpl.id);
    setCloneError(false);
    try {
      // Omit the second argument entirely for a plain one-click clone
      // (no variables): callers that only handle the simple case keep
      // working unchanged.
      if (options) await onCloneStarterTemplate?.(tpl, options);
      else await onCloneStarterTemplate?.(tpl);
      setOpenFormId(null);
    } catch {
      setCloneError(true);
    } finally {
      setCloningId(null);
    }
  };

  const openStarterForm = (tpl: StarterTemplate) => {
    setOpenFormId(tpl.id);
    setFormTitle('');
    setFormMissing(new Set());
    const defaults: Record<string, string> = {};
    for (const v of tpl.variables ?? []) defaults[v.name] = v.default;
    setFormValues(defaults);
  };

  const closeStarterForm = () => setOpenFormId(null);

  useEffect(() => {
    if (openFormId) firstFieldRef.current?.focus();
  }, [openFormId]);

  const submitStarterForm = (tpl: StarterTemplate) => {
    const missing = new Set(
      (tpl.variables ?? [])
        .filter(v => v.required && !(formValues[v.name] ?? '').trim())
        .map(v => v.name),
    );
    if (missing.size > 0) {
      setFormMissing(missing);
      return;
    }
    const title = formTitle.trim();
    const variables = Object.fromEntries(
      Object.entries(formValues).filter(([, v]) => v.trim() !== ''),
    );
    void cloneStarter(tpl, { ...(title ? { title } : {}), variables });
  };

  const onStarterFormKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      closeStarterForm();
    }
  };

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

  const starterList = useMemo(
    () => starters.filter(tpl => match(
      tpl.title, tpl.description, tpl.category, tpl.pad_type, ...tpl.tags,
    )),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [q, starters],
  );

  /* ── keyboard grid navigation (#33) ──
     Every card is a real button (Enter creates), but arrows were inert
     and reaching the last template meant Tabbing through all of them.
     Left/Right walk the cards in reading order across sections,
     Up/Down jump to the nearest card in the row above/below (same
     column when the grid allows), Home/End go to the ends. Focus
     only; creation stays on Enter/Space. ArrowDown in the search
     field enters the grid, ArrowUp from the first row returns. */
  const galleryCards = (root: HTMLElement) =>
    Array.from(root.querySelectorAll<HTMLButtonElement>(
      '.tpl-gallery__card:not(:disabled):not(.tpl-gallery__card--form)',
    ));
  const onGalleryKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const root = e.currentTarget;
    const target = e.target as HTMLElement;
    if (target.closest('.tpl-gallery__search')) {
      if (e.key !== 'ArrowDown') return;
      const first = galleryCards(root)[0];
      if (first) { e.preventDefault(); first.focus(); }
      return;
    }
    const card = target.closest<HTMLButtonElement>('.tpl-gallery__card');
    if (!card) return;
    if (!['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
    const cards = galleryCards(root);
    const at = cards.indexOf(card);
    if (at < 0) return;
    let next: HTMLButtonElement | undefined;
    if (e.key === 'Home') next = cards[0];
    else if (e.key === 'End') next = cards.at(-1);
    else if (e.key === 'ArrowRight') next = cards[at + 1];
    else if (e.key === 'ArrowLeft') next = cards[at - 1];
    else {
      const step = e.key === 'ArrowDown' ? 1 : -1;
      const rect = card.getBoundingClientRect();
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const rows = cards
        .filter(c => c !== card)
        .map(c => {
          const r = c.getBoundingClientRect();
          return { el: c, x: r.left + r.width / 2, y: r.top + r.height / 2 };
        })
        .filter(c => (c.y - cy) * step > 10);
      if (rows.length > 0) {
        const nearestRowY = step > 0
          ? Math.min(...rows.map(c => c.y))
          : Math.max(...rows.map(c => c.y));
        next = rows
          .filter(c => Math.abs(c.y - nearestRowY) <= 10)
          .sort((a, b) => Math.abs(a.x - cx) - Math.abs(b.x - cx))[0]?.el;
      } else if (step < 0) {
        const search = root.querySelector<HTMLInputElement>('.tpl-gallery__search input');
        if (search) { e.preventDefault(); search.focus(); }
        return;
      }
    }
    if (next) { e.preventDefault(); next.focus(); }
    else if (e.key === 'Home' || e.key === 'End') e.preventDefault();
  };

  const sections: { id: Exclude<Category, 'all'>; labelKey: string; count: number; node: React.ReactNode }[] = [
    {
      id: 'starter', labelKey: 'templates.galleryStarter', count: starterList.length,
      node: startersError ? (
        <p className="tpl-gallery__hint" role="alert">{t('templates.galleryStarterError')}</p>
      ) : (
        <div className="tpl-gallery__grid">
          {starterList.map(tpl => (
            openFormId === tpl.id ? (
              <div
                key={tpl.id}
                className="tpl-gallery__card tpl-gallery__card--form"
                role="group"
                aria-label={tpl.title}
                onKeyDown={onStarterFormKeyDown}
              >
                <span className="tpl-gallery__name">{tpl.title}</span>
                <form
                  noValidate
                  onSubmit={e => { e.preventDefault(); submitStarterForm(tpl); }}
                >
                  <Input
                    ref={firstFieldRef}
                    label={t('templates.cloneTitleLabel')}
                    placeholder={tpl.title}
                    value={formTitle}
                    onChange={e => setFormTitle(e.target.value)}
                  />
                  {(tpl.variables ?? []).map(v => (
                    <Input
                      key={v.name}
                      label={v.required ? `${v.label} *` : v.label}
                      required={v.required}
                      placeholder={v.placeholder || undefined}
                      value={formValues[v.name] ?? ''}
                      onChange={e => setFormValues(prev => ({ ...prev, [v.name]: e.target.value }))}
                      {...(formMissing.has(v.name) ? { error: t('templates.cloneRequiredError') } : {})}
                    />
                  ))}
                  <p className="tpl-gallery__hint">{t('templates.cloneAutoHint')}</p>
                  <span className="tpl-gallery__formActions">
                    <Button type="button" variant="ghost" size="sm" onClick={closeStarterForm}>
                      {t('templates.cloneCancel')}
                    </Button>
                    <Button type="submit" size="sm" disabled={cloningId !== null} aria-busy={cloningId === tpl.id}>
                      {cloningId === tpl.id ? t('templates.cloning') : t('templates.cloneSubmit')}
                    </Button>
                  </span>
                </form>
              </div>
            ) : (
              <button
                key={tpl.id}
                className="tpl-gallery__card"
                disabled={cloningId !== null}
                aria-busy={cloningId === tpl.id}
                onClick={() => {
                  if ((tpl.variables ?? []).length > 0) openStarterForm(tpl);
                  else void cloneStarter(tpl);
                }}
              >
                <span className="tpl-preview tpl-preview--md" aria-hidden="true">
                  {tpl.preview.slice(0, 3).map((line, i) => (
                    <span key={i} className={i === 0 ? 'tpl-preview__line tpl-preview__line--head' : 'tpl-preview__line'}>
                      {line}
                    </span>
                  ))}
                </span>
                <span className="tpl-gallery__name">{tpl.title}</span>
                <span className="tpl-gallery__desc">{tpl.description}</span>
                <span className="tpl-gallery__meta">
                  <Badge>{t(`templates.category_${tpl.category}`)}</Badge>
                  <Badge>{t(`templates.padType_${tpl.pad_type}`)}</Badge>
                  {tpl.flashcard_count > 0 && (
                    <Badge>{t('templates.flashcardCount', { count: tpl.flashcard_count })}</Badge>
                  )}
                </span>
                <span className="tpl-gallery__clone">
                  {cloningId === tpl.id ? t('templates.cloning') : t('templates.clone')}
                </span>
              </button>
            )
          ))}
        </div>
      ),
    },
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
    { id: 'starter', labelKey: 'templates.galleryStarter' },
    { id: 'canvas', labelKey: 'templates.galleryCanvas' },
    { id: 'document', labelKey: 'templates.galleryDocument' },
    { id: 'mine', labelKey: 'templates.galleryMine' },
  ];

  return (
    <div className="tpl-gallery" onKeyDown={onGalleryKeyDown}>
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
        <div className="tpl-gallery__filters" role="tablist" aria-label={t('templates.galleryFilterLabel')} onKeyDown={tabListKeyDown}>
          {categories.map(c => (
            <Button
              key={c.id}
              variant="ghost"
              size="sm"
              role="tab"
              aria-selected={category === c.id}
              tabIndex={category === c.id ? 0 : -1}
              className={`tpl-gallery__chip ${category === c.id ? 'active' : ''}`}
              onClick={() => setCategory(c.id)}
            >
              {t(c.labelKey)}
            </Button>
          ))}
        </div>
      </div>

      {cloneError && (
        <p className="tpl-gallery__hint" role="alert">{t('templates.cloneError')}</p>
      )}
      {totalVisible === 0 && category !== 'mine' && !startersError ? (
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
