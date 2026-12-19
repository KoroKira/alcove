import React, { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { PenLine, Trash2 } from 'lucide-react';
import { DOCUMENT_TEMPLATES, type DocumentTemplate } from '../constants/documentTemplates';
import { loadUserTemplates, deleteUserTemplate, type UserDocTemplate } from '../constants/userTemplates';
import { MarkdownTemplatePreview } from './TemplatePreview';
import './DocumentTemplateDialog.scss';

interface Props {
  /** Escape hatch from the template choice: blank drawing page. */
  onBlankDrawing?: () => void;
  onSelect: (template: DocumentTemplate) => void;
  onSelectUser?: (template: UserDocTemplate) => void;
  onClose: () => void;
}

const DocumentTemplateDialog: React.FC<Props> = ({ onBlankDrawing, onSelect, onSelectUser, onClose }) => {
  const { t } = useTranslation();
  const overlayRef = useRef<HTMLDivElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const [userTpls, setUserTpls] = useState<UserDocTemplate[]>(loadUserTemplates);

  // Modal keyboard contract (same as the Dialog primitive): focus moves
  // in on open, Tab cycles inside, Escape closes, focus is restored.
  useEffect(() => {
    const previouslyFocused = document.activeElement;
    const node = dialogRef.current;
    (node?.querySelector<HTMLElement>('[data-autofocus]') ?? node?.querySelector<HTMLElement>('button:not([disabled])'))?.focus();
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { onClose(); return; }
      if (e.key !== 'Tab' || !node) return;
      const focusable = Array.from(node.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ));
      if (focusable.length === 0) { e.preventDefault(); return; }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
    };
    document.addEventListener('keydown', handler);
    return () => {
      document.removeEventListener('keydown', handler);
      if (previouslyFocused instanceof HTMLElement) previouslyFocused.focus();
    };
  }, [onClose]);

  const handleDeleteUser = (e: React.MouseEvent, id: string) => {
    e.stopPropagation();
    deleteUserTemplate(id);
    setUserTpls(loadUserTemplates());
  };

  const handleSelectUser = (tpl: UserDocTemplate) => {
    if (onSelectUser) {
      onSelectUser(tpl);
    } else {
      // Adapter: convert UserDocTemplate to DocumentTemplate shape
      onSelect({
        id: tpl.id,
        titleKey: tpl.title,
        descKey: tpl.createdAt.slice(0, 10),
        content: () => tpl.content,
      });
    }
  };

  return (
    <div
      className="doc-tmpl-overlay"
      ref={overlayRef}
      onClick={e => { if (e.target === overlayRef.current) onClose(); }}
    >
      <div
        className="doc-tmpl"
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <div className="doc-tmpl__header">
          <h2 className="doc-tmpl__title" id={titleId}>{t('templates.title')}</h2>
          <p className="doc-tmpl__subtitle">{t('templates.subtitle')}</p>
        </div>

        {onBlankDrawing && (
          <button type="button" className="doc-tmpl__drawing" onClick={onBlankDrawing}>
            <PenLine size={18} aria-hidden="true" />
            <span>
              <strong>{t('create.blankDrawing')}</strong>
              <small>{t('create.blankDrawingHint')} · ⌘⇧D</small>
            </span>
          </button>
        )}

        {/* Built-in templates: secondary, never imposed */}
        <div className="doc-tmpl__grid">
          {DOCUMENT_TEMPLATES.map(tmpl => (
            <button key={tmpl.id} className="doc-tmpl__card" {...(tmpl.id === 'blank' ? { 'data-autofocus': true } : {})} onClick={() => onSelect(tmpl)}>
              <MarkdownTemplatePreview content={tmpl.content()} />
              <span className="doc-tmpl__card-title">{t(tmpl.titleKey)}</span>
              <span className="doc-tmpl__card-desc">{t(tmpl.descKey)}</span>
            </button>
          ))}
        </div>

        {/* User templates */}
        {userTpls.length > 0 && (
          <>
            <p className="doc-tmpl__section-label">{t('templates.myTemplates')}</p>
            <div className="doc-tmpl__grid">
              {userTpls.map(tpl => (
                <div key={tpl.id} className="doc-tmpl__card-wrap">
                  <button
                    className="doc-tmpl__card doc-tmpl__card--user"
                    onClick={() => handleSelectUser(tpl)}
                  >
                    <MarkdownTemplatePreview content={tpl.content} />
                    <span className="doc-tmpl__card-title">{tpl.title}</span>
                    <span className="doc-tmpl__card-desc">{tpl.createdAt.slice(0, 10)}</span>
                  </button>
                  <button
                    className="doc-tmpl__card-del"
                    onClick={e => handleDeleteUser(e, tpl.id)}
                    title={t('templates.deleteTemplate')}
                    aria-label={t('templates.deleteTemplate')}
                  >
                    <Trash2 size={12} aria-hidden="true" />
                  </button>
                </div>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
};

export default DocumentTemplateDialog;
