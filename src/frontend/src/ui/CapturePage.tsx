/**
 * Zero-friction capture page — the landing spot for the bookmarklet and
 * the PWA share target (`/capture?url=…&text=…&title=…`).
 *
 * Arriving with parameters captures immediately (that is the whole point:
 * one click / one share, no form). The Idempotency-Key is derived from the
 * draft itself, so reloading the page or re-sharing the same link replays
 * the same capture instead of creating duplicates. Arriving bare shows a
 * small manual form (URL and/or text).
 *
 * Rendered instead of the full app (see index.tsx): no canvas, no sidebar,
 * just the capture — fast on mobile, where share targets land.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { BookmarkPlus, Check, ExternalLink, Link2, Loader2 } from 'lucide-react';
import { apiV1, type ApiCaptureRequest, type ApiCaptureResult } from '../api/client';
import { useAuthStatus } from '../hooks/useAuthStatus';
import { parseCaptureParams, type CaptureDraft } from '../lib/capture';
import { applyTheme, loadSavedTheme } from '../themes';
import './CapturePage.scss';

applyTheme(loadSavedTheme());

type Status = 'idle' | 'saving' | 'saved' | 'error';

/** Stable, non-cryptographic draft fingerprint for the Idempotency-Key. */
function draftKey(draft: CaptureDraft): string {
  const raw = `${draft.url}\n${draft.title}\n${draft.text}`;
  let hash = 5381;
  for (let i = 0; i < raw.length; i += 1) {
    hash = ((hash << 5) + hash + raw.charCodeAt(i)) >>> 0;
  }
  return `capture-page-${hash.toString(16)}-${raw.length}`;
}

export default function CapturePage() {
  const { t } = useTranslation();
  const { isAuthenticated, isLoading: authLoading } = useAuthStatus();
  const initial = useMemo(
    () => parseCaptureParams(new URLSearchParams(window.location.search)),
    [],
  );
  const arrivedWithDraft = Boolean(initial.url || initial.text);
  const [draft, setDraft] = useState<CaptureDraft>(initial);
  const [status, setStatus] = useState<Status>('idle');
  const [result, setResult] = useState<ApiCaptureResult | null>(null);
  const [error, setError] = useState('');
  const autoTried = useRef(false);

  const save = useCallback(async (toSave: CaptureDraft) => {
    if (!toSave.url.trim() && !toSave.text.trim()) return;
    setStatus('saving');
    setError('');
    try {
      const body: ApiCaptureRequest = {};
      if (toSave.url.trim()) body.url = toSave.url.trim();
      if (toSave.text.trim()) body.text = toSave.text.trim();
      if (toSave.title.trim()) body.title = toSave.title.trim();
      const captured = await apiV1.capture(body, {
        headers: { 'Idempotency-Key': draftKey(toSave) },
      });
      setResult(captured);
      setStatus('saved');
    } catch (cause) {
      setStatus('error');
      setError(cause instanceof Error && cause.message ? cause.message : t('capture.failed'));
    }
  }, [t]);

  // One share / one bookmarklet click = captured. No extra tap.
  useEffect(() => {
    if (!arrivedWithDraft || autoTried.current) return;
    if (authLoading || !isAuthenticated) return;
    autoTried.current = true;
    void save(initial);
  }, [arrivedWithDraft, authLoading, isAuthenticated, initial, save]);

  const reset = () => {
    autoTried.current = true; // manual mode from here on
    setDraft({ url: '', text: '', title: '' });
    setResult(null);
    setStatus('idle');
    window.history.replaceState({}, '', '/capture');
  };

  return (
    <main className="capture-page">
      <div className="capture-page__card">
        <header className="capture-page__header">
          <span className="capture-page__mark" aria-hidden="true">
            <BookmarkPlus size={18} />
          </span>
          <div>
            <h1>{t('capture.title')}</h1>
            <p>{t('capture.subtitle')}</p>
          </div>
        </header>

        {authLoading ? (
          <p className="capture-page__state" role="status">
            <Loader2 size={16} className="capture-page__spin" /> {t('capture.checkingAuth')}
          </p>
        ) : !isAuthenticated ? (
          <div className="capture-page__state">
            <p>{t('capture.loginRequired')}</p>
            {(draft.url || draft.text) && (
              <p className="capture-page__preview">{draft.title || draft.url || draft.text}</p>
            )}
            <a className="capture-page__primary" href="/">
              {t('capture.openAlcove')}
            </a>
          </div>
        ) : status === 'saved' && result ? (
          <div className="capture-page__state" role="status">
            <p className="capture-page__saved">
              <Check size={16} /> {t('capture.saved')}
            </p>
            <p className="capture-page__preview">{result.pad.display_name}</p>
            <div className="capture-page__actions">
              <a className="capture-page__primary" href={`/pad/${result.pad.id}`}>
                {t('capture.openPad')} <ExternalLink size={14} />
              </a>
              <button type="button" className="capture-page__ghost" onClick={reset}>
                {t('capture.another')}
              </button>
            </div>
          </div>
        ) : (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void save(draft);
            }}
          >
            <label className="capture-page__field">
              <span>{t('capture.urlLabel')}</span>
              <span className="capture-page__url">
                <Link2 size={14} aria-hidden="true" />
                <input
                  type="url"
                  inputMode="url"
                  placeholder="https://…"
                  value={draft.url}
                  onChange={(event) => setDraft({ ...draft, url: event.target.value })}
                />
              </span>
            </label>
            <label className="capture-page__field">
              <span>{t('capture.titleLabel')}</span>
              <input
                type="text"
                value={draft.title}
                onChange={(event) => setDraft({ ...draft, title: event.target.value })}
              />
            </label>
            <label className="capture-page__field">
              <span>{t('capture.textLabel')}</span>
              <textarea
                rows={6}
                placeholder={t('capture.textPlaceholder')}
                value={draft.text}
                onChange={(event) => setDraft({ ...draft, text: event.target.value })}
              />
            </label>
            <p className="capture-page__hint">
              {draft.text.trim() ? t('capture.hintText') : t('capture.hintUrl')}
            </p>
            {status === 'error' && (
              <p className="capture-page__error" role="alert">{error}</p>
            )}
            <button
              type="submit"
              className="capture-page__primary capture-page__submit"
              disabled={status === 'saving' || (!draft.url.trim() && !draft.text.trim())}
            >
              {status === 'saving' ? (
                <>
                  <Loader2 size={15} className="capture-page__spin" /> {t('capture.saving')}
                </>
              ) : (
                t('capture.save')
              )}
            </button>
          </form>
        )}
      </div>
    </main>
  );
}
