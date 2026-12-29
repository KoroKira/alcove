/**
 * Zero-friction capture page — the landing spot for the bookmarklet and
 * the separate /capture/share preview (`/capture?url=…&text=…&title=…`).
 *
 * Arriving at /capture with parameters captures immediately (that is the whole point:
 * one click / one share, no form). The Idempotency-Key is derived from the
 * draft itself, so reloading the page or re-sharing the same link replays
 * the same capture instead of creating duplicates. Arriving bare shows a
 * small manual form (URL and/or text).
 *
 * Rendered instead of the full app (see index.tsx): no canvas, no sidebar,
 * just the capture — fast on mobile, where share targets land.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { BookmarkPlus, Check, ExternalLink, Link2, Loader2 } from 'lucide-react';
import { apiFetch, apiV1, type ApiCaptureRequest, type ApiCaptureResult } from '../api/client';
import IngestSuggestions, { type IngestSelection } from './IngestSuggestions';
import { useAuthStatus } from '../hooks/useAuthStatus';
import { parseCaptureParams, parseShareParams, shareError, type CaptureDraft } from '../lib/capture';
import { applyTheme, loadSavedTheme } from '../themes';
import './CapturePage.scss';

applyTheme(loadSavedTheme());

type Status = 'idle' | 'saving' | 'saved' | 'error';

/** Stable, non-cryptographic draft fingerprint for the Idempotency-Key. */
function draftKey(raw: string): string {
  let hash = 5381;
  for (let i = 0; i < raw.length; i += 1) {
    hash = ((hash << 5) + hash + raw.charCodeAt(i)) >>> 0;
  }
  return `capture-page-${hash.toString(16)}-${raw.length}`;
}

export default function CapturePage() {
  const { t, i18n } = useTranslation();
  const { isAuthenticated, isLoading: authLoading } = useAuthStatus();
  const shared = window.location.pathname === '/capture/share';
  const { draft: initial, unsupported } = useMemo(() => {
    const params = new URLSearchParams(window.location.search);
    return shared ? parseShareParams(params) : { draft: parseCaptureParams(params), unsupported: false };
  }, [shared]);
  const [folder, setFolder] = useState('');
  const [tagInput, setTagInput] = useState('');
  const arrivedWithDraft = Boolean(initial.url || initial.text);
  const [draft, setDraft] = useState<CaptureDraft>(initial);
  const tags = useMemo(() => tagInput.split(',').map(tag => tag.trim()).filter(Boolean), [tagInput]);
  const validation = shared ? (unsupported ? 'shareCapture.files' : shareError(draft, tags)) : '';
  const [status, setStatus] = useState<Status>('idle');
  const [result, setResult] = useState<ApiCaptureResult | null>(null);
  const [error, setError] = useState('');
  const autoTried = useRef(false);
  // Lot B: after the zero-friction save, suggestions are one explicit
  // tap away (never auto-generated on a share target, never applied
  // without the Apply button below).
  const [suggestContent, setSuggestContent] = useState<string | null>(null);
  const [selection, setSelection] = useState<IngestSelection>({ tags: [], cards: [], folder: null });
  const [applyState, setApplyState] = useState<'idle' | 'applying' | 'applied' | 'error'>('idle');

  const save = useCallback(async (toSave: CaptureDraft) => {
    if (validation) return;
    if (!toSave.url.trim() && !toSave.text.trim()) return;
    setStatus('saving');
    setError('');
    try {
      const body: ApiCaptureRequest = {};
      if (toSave.url.trim()) body.url = toSave.url.trim();
      if (toSave.text.trim()) body.text = toSave.text.trim();
      if (toSave.title.trim()) body.title = toSave.title.trim();
      if (shared) {
        body.source = 'share-target';
        if (folder.trim()) body.folder = folder.trim();
        if (tags.length) body.tags = tags;
      }
      const captured = await apiV1.capture(body, {
        headers: { 'Idempotency-Key': shared
          ? 'share-' + draftKey(JSON.stringify(body))
          : draftKey(`${toSave.url}\n${toSave.title}\n${toSave.text}`) },
      });
      setResult(captured);
      setStatus('saved');
    } catch (cause) {
      setStatus('error');
      setError(cause instanceof Error && cause.message ? cause.message : t('capture.failed'));
    }
  }, [t, shared, folder, tags, validation]);

  // Only the legacy bookmarklet saves automatically.
  useEffect(() => {
    if (shared || !arrivedWithDraft || autoTried.current) return;
    if (authLoading || !isAuthenticated) return;
    autoTried.current = true;
    void save(initial);
  }, [shared, arrivedWithDraft, authLoading, isAuthenticated, initial, save]);

  const openSuggestions = async () => {
    if (!result) return;
    if (draft.text.trim()) { setSuggestContent(draft.text); return; }
    try {
      const resp = await apiFetch(`/api/pad/${result.pad.id}`);
      const data = resp.ok ? await resp.json() : null;
      setSuggestContent(typeof data?.content === 'string' ? data.content : result.pad.display_name);
    } catch {
      setSuggestContent(result.pad.display_name);
    }
  };

  const applySelection = async () => {
    if (!result || applyState === 'applying') return;
    setApplyState('applying');
    try {
      const padId = result.pad.id;
      if (selection.tags.length) {
        const tags = [...new Set([...(result.pad.tags ?? []), ...selection.tags])].slice(0, 20);
        await apiFetch(`/api/pad/${padId}/tags`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ tags }),
        });
      }
      if (selection.folder) {
        await apiFetch(`/api/pad/${padId}/folder`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ folder: selection.folder }),
        });
      }
      if (selection.cards.length) {
        await apiFetch('/api/review/cards', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            cards: selection.cards.map((c) => ({
              question: c.question, answer: c.answer, pad_id: padId,
              pad_title: result.pad.display_name.slice(0, 200), origin: 'generated',
            })),
            today: Math.floor(Date.now() / 86400000),
          }),
        });
      }
      setApplyState('applied');
    } catch {
      setApplyState('error');
    }
  };

  const reset = () => {
    autoTried.current = true; // manual mode from here on
    setDraft({ url: '', text: '', title: '' });
    setResult(null);
    setSuggestContent(null);
    setApplyState('idle');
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
            <p>{t(shared ? 'shareCapture.subtitle' : 'capture.subtitle')}</p>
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
              <button type="button" className="capture-page__ghost" onClick={shared ? () => window.location.assign('/capture') : reset}>
                {t('capture.another')}
              </button>
              {suggestContent === null && (
                <button type="button" className="capture-page__ghost" onClick={() => void openSuggestions()}>
                  {t('capture.suggestions')}
                </button>
              )}
            </div>
            {suggestContent !== null && (
              <>
                <IngestSuggestions
                  title={result.pad.display_name}
                  markdown={suggestContent}
                  lang={i18n.language.startsWith('fr') ? 'fr' : 'en'}
                  excludePadId={result.pad.id}
                  onChange={setSelection}
                />
                {applyState === 'applied' ? (
                  <p className="capture-page__saved">{t('capture.suggestionsApplied')}</p>
                ) : (
                  <button
                    type="button"
                    className="capture-page__primary"
                    disabled={applyState === 'applying'
                      || (!selection.tags.length && !selection.cards.length && !selection.folder)}
                    onClick={() => void applySelection()}
                  >
                    {t('capture.suggestionsApply')}
                  </button>
                )}
                {applyState === 'error' && (
                  <p className="capture-page__error" role="alert">{t('capture.suggestionsFailed')}</p>
                )}
              </>
            )}
          </div>
        ) : (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              if (status !== 'saving') void save(draft);
            }}
          >
            <label className="capture-page__field">
              <span>{t('capture.urlLabel')}</span>
              <span className="capture-page__url">
                <Link2 size={14} aria-hidden="true" />
                <input
                  type={shared ? 'text' : 'url'}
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
            {shared && (
              <>
                <label className="capture-page__field">
                  <span>{t('shareCapture.folder')}</span>
                  <input value={folder} maxLength={80} onChange={event => setFolder(event.target.value)} />
                </label>
                <label className="capture-page__field">
                  <span>{t('shareCapture.tags')}</span>
                  <input value={tagInput} onChange={event => setTagInput(event.target.value)} />
                </label>
                {validation && <p className="capture-page__error" role="alert">{t(validation)}</p>}
              </>
            )}
            {validation !== 'shareCapture.files' && (
              <p className="capture-page__hint">
                {shared ? t('shareCapture.files') : t(draft.text.trim() ? 'capture.hintText' : 'capture.hintUrl')}
              </p>
            )}
            {status === 'error' && (
              <p className="capture-page__error" role="alert">{error}</p>
            )}
            <button
              type="submit"
              className="capture-page__primary capture-page__submit"
              disabled={Boolean(validation) || status === 'saving' || (!draft.url.trim() && !draft.text.trim())}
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
