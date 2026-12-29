/**
 * Answer-scope selector (#508): library / web / both, visible before the
 * question is asked — never an implicit default the user has to discover.
 * When web or both is picked, the explicit URLs (capped, pasted one per
 * line) that the web periphery will fetch server-side are entered here.
 * Siblings with ChatFilters (library-only date/kind/tag/folder scope,
 * #492), which keeps applying to the library side regardless of this
 * selector.
 */
import React, { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { type AnswerScope, WEB_SOURCES_MAX_URLS } from '../lib/rag';
import './AnswerScopePicker.scss';

interface Props {
  scope: AnswerScope;
  onScopeChange: (scope: AnswerScope) => void;
  urls: string[];
  onUrlsChange: (urls: string[]) => void;
}

const SCOPES = ['base', 'web', 'both'] as const;

function parseUrls(raw: string): { valid: string[]; invalid: string[] } {
  const lines = Array.from(new Set(
    raw.split(/\r?\n/).map(l => l.trim()).filter(Boolean),
  ));
  const valid: string[] = [];
  const invalid: string[] = [];
  for (const line of lines) {
    if (/^https?:\/\//i.test(line) && line.length <= 2000) valid.push(line);
    else invalid.push(line);
  }
  return {
    valid: valid.slice(0, WEB_SOURCES_MAX_URLS),
    invalid: [...invalid, ...valid.slice(WEB_SOURCES_MAX_URLS)],
  };
}

export function AnswerScopePicker({ scope, onScopeChange, urls, onUrlsChange }: Props) {
  const { t } = useTranslation();
  const [raw, setRaw] = useState(() => urls.join('\n'));
  const { invalid } = useMemo(() => parseUrls(raw), [raw]);

  function handleRawChange(next: string) {
    setRaw(next);
    onUrlsChange(parseUrls(next).valid);
  }

  return (
    <fieldset className="answer-scope">
      <legend>{t('answerScope.legend')}</legend>
      <div className="answer-scope__options" role="radiogroup" aria-label={t('answerScope.legend')}>
        {SCOPES.map(opt => (
          <label key={opt} className="answer-scope__option">
            <input
              type="radio"
              name="answer-scope"
              value={opt}
              checked={scope === opt}
              onChange={() => onScopeChange(opt)}
            />
            {t(`answerScope.${opt}`)}
          </label>
        ))}
      </div>
      {scope !== 'base' && (
        <div className="web-sources">
          <label className="web-sources__label" htmlFor="web-sources-urls">
            {t('webSources.label')}
          </label>
          <textarea
            id="web-sources-urls"
            className="web-sources__input"
            placeholder={t('webSources.placeholder')}
            value={raw}
            maxLength={WEB_SOURCES_MAX_URLS * 2000}
            onChange={e => handleRawChange(e.target.value)}
            rows={2}
          />
          <div className="web-sources__hint">{t('webSources.hint')}</div>
          {invalid.length > 0 && (
            <ul className="web-sources__invalid">
              {invalid.map((u, i) => (
                <li key={`${u}-${i}`}>{t('webSources.invalidUrl', { url: u.slice(0, 120) })}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </fieldset>
  );
}
