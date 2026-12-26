import React, { useState } from 'react';
import { Plus, Trash2, ExternalLink } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { FieldDef, FieldValue, Attachment } from './fieldTypes';
import { uid, getFieldValue, setFieldValue } from './fieldTypes';
import './FieldEditor.scss';

/* ── Field value row (single field display + edit) ── */

interface FieldValueRowProps {
  field: FieldDef;
  values: FieldValue[];
  onChange: (values: FieldValue[]) => void;
}

export function FieldValueRow({ field, values, onChange }: FieldValueRowProps) {
  const { t } = useTranslation();
  const val = getFieldValue(values, field.id);
  const set = (v: string | number | boolean | null) =>
    onChange(setFieldValue(values, field.id, v));

  let input: React.ReactNode;

  switch (field.type) {
    case 'text':
      input = (
        <input
          className="field-val__input"
          aria-label={field.name}
          value={(val as string) ?? ''}
          placeholder="—"
          onChange={e => set(e.target.value)}
        />
      );
      break;
    case 'number':
      input = (
        <input
          className="field-val__input field-val__input--num"
          aria-label={field.name}
          type="number"
          value={(val as number) ?? ''}
          placeholder="—"
          onChange={e => set(e.target.value === '' ? null : Number(e.target.value))}
        />
      );
      break;
    case 'date':
      input = (
        <input
          className="field-val__input field-val__input--date"
          aria-label={field.name}
          type="date"
          value={(val as string) ?? ''}
          onChange={e => set(e.target.value || null)}
        />
      );
      break;
    case 'checkbox':
      input = (
        <input
          type="checkbox"
          className="field-val__checkbox"
          aria-label={field.name}
          checked={!!val}
          onChange={e => set(e.target.checked)}
        />
      );
      break;
    case 'select':
      input = (
        <select
          className="field-val__select"
          aria-label={field.name}
          value={(val as string) ?? ''}
          onChange={e => set(e.target.value || null)}
        >
          <option value="">—</option>
          {(field.options ?? []).map(opt => (
            <option key={opt} value={opt}>{opt}</option>
          ))}
        </select>
      );
      break;
    case 'url':
      input = (
        <div className="field-val__url-row">
          <input
            className="field-val__input"
            aria-label={field.name}
            value={(val as string) ?? ''}
            placeholder="https://…"
            onChange={e => set(e.target.value || null)}
          />
          {val && (
            <a href={val as string} target="_blank" rel="noreferrer" className="field-val__url-open" aria-label={t('fieldEditor.openLink')} title={t('fieldEditor.openLink')}>
              <ExternalLink size={12} />
            </a>
          )}
        </div>
      );
      break;
  }

  return (
    <div className="field-val__row">
      <span className="field-val__label">{field.name}</span>
      <div className="field-val__control">{input}</div>
    </div>
  );
}

/* ── Attachment list ── */

interface AttachmentListProps {
  attachments: Attachment[];
  onChange: (a: Attachment[]) => void;
}

export function AttachmentList({ attachments, onChange }: AttachmentListProps) {
  const { t } = useTranslation();
  const [adding, setAdding] = useState(false);
  const [url, setUrl] = useState('');
  const [name, setName] = useState('');

  const add = () => {
    if (!url.trim()) return;
    const att: Attachment = { id: uid(), name: name.trim() || url, url: url.trim() };
    onChange([...attachments, att]);
    setUrl(''); setName(''); setAdding(false);
  };

  return (
    <div className="attach-list">
      {attachments.map(a => (
        <div key={a.id} className="attach-list__item">
          <a href={a.url} target="_blank" rel="noreferrer" className="attach-list__link">
            <ExternalLink size={11} /> {a.name}
          </a>
          <button className="attach-list__del" aria-label={t('fieldEditor.deleteAttachment')} title={t('fieldEditor.deleteAttachment')} onClick={() => onChange(attachments.filter(x => x.id !== a.id))}>
            <Trash2 size={11} />
          </button>
        </div>
      ))}

      {adding ? (
        <div className="attach-list__form">
          <input autoFocus placeholder={t('fieldEditor.urlPlaceholder')} aria-label={t('fieldEditor.urlPlaceholder')} value={url} onChange={e => setUrl(e.target.value)}
            className="attach-list__input" onKeyDown={e => { if (e.key === 'Enter') add(); if (e.key === 'Escape') setAdding(false); }} />
          <input placeholder={t('fieldEditor.nameOptionalPlaceholder')} aria-label={t('fieldEditor.nameOptionalPlaceholder')} value={name} onChange={e => setName(e.target.value)}
            className="attach-list__input" onKeyDown={e => { if (e.key === 'Enter') add(); }} />
          <div style={{ display: 'flex', gap: 6 }}>
            <button className="schema-editor__btn schema-editor__btn--primary" onClick={add}>{t('fieldEditor.add')}</button>
            <button className="schema-editor__btn" onClick={() => setAdding(false)}>{t('fieldEditor.cancel')}</button>
          </div>
        </div>
      ) : (
        <button className="attach-list__new" onClick={() => setAdding(true)}>
          <Plus size={11} /> {t('fieldEditor.addLink')}
        </button>
      )}
    </div>
  );
}
