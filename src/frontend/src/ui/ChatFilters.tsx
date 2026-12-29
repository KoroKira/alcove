import React from 'react';
import { useTranslation } from 'react-i18next';
import type { ChatScope } from '../lib/rag';
import './ChatFilters.scss';

export function ChatFilters({ value, change }: { value: ChatScope; change: (v: ChatScope) => void }) {
  const { t } = useTranslation();
  function update(key: keyof ChatScope, input: string) {
    const next = { ...value, [key]: input };
    if (!input) delete next[key];
    change(next);
  }
  return (
    <fieldset className="chat-filters">
      <legend>{t('chatFilters.scope')}</legend>
      {(['since', 'until', 'kind', 'tag', 'folder'] as const).map(key => (
        <label key={key}>{t(`chatFilters.${key}`)}
          {key === 'kind' ? (
            <select value={value.kind ?? ''} onChange={e => update(key, e.target.value)}>
              <option value="">{t('chatFilters.all')}</option>
              {['document', 'canvas', 'kanban', 'gantt', 'latex', 'database', 'attachment'].map(type =>
                <option key={type} value={type}>{t(`chatFilters.${type}`)}</option>)}
            </select>
          ) : (
            <input type={key === 'since' || key === 'until' ? 'date' : 'text'}
              min={key === 'until' ? value.since : undefined}
              max={key === 'since' ? value.until : undefined}
              maxLength={key === 'tag' ? 50 : 80} value={value[key] ?? ''}
              onChange={e => update(key, e.target.value)} />
          )}
        </label>
      ))}
    </fieldset>
  );
}
