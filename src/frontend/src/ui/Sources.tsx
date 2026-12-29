/**
 * Followed sources (#506): opt-in RSS/Atom feeds, deduplicated digest.
 *
 * Following a source never creates a pad by itself: a check only ever
 * fills a bounded digest (new entries, or duplicates flagged with
 * their reason). Turning a digest entry into a pad is the one
 * explicit gesture here ("Capturer"), which reuses the same capture
 * pipeline as any other link -- it lands in the inbox like any other
 * capture, never auto-organized.
 */
import React, { useCallback, useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api, ApiError } from '../api/client';
import './Sources.scss';

interface SourceFeed {
  id: string;
  url: string;
  label: string | null;
  enabled: boolean;
  last_checked_at: string | null;
  last_check_ok: boolean | null;
  last_check_error: string | null;
  last_new_count: number;
  last_duplicate_count: number;
}

interface DigestEntry {
  id: string;
  source_id: string;
  source_label: string | null;
  title: string;
  summary: string | null;
  canonical_url: string | null;
  discovered_at: string | null;
  status: 'new' | 'duplicate' | 'captured';
  duplicate_reason: string | null;
}

type DigestTarget = 'global' | string;

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiError && err.message) return err.message;
  return fallback;
}

function sourceName(source: SourceFeed): string {
  return source.label || source.url;
}

export default function Sources() {
  const { t, i18n } = useTranslation();
  const id = useId();
  const [sources, setSources] = useState<SourceFeed[] | null>(null);
  const [maxSources, setMaxSources] = useState(20);
  const [loadError, setLoadError] = useState('');
  const [loadAttempt, setLoadAttempt] = useState(0);

  const [url, setUrl] = useState('');
  const [label, setLabel] = useState('');
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [message, setMessage] = useState('');
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);

  const [expanded, setExpanded] = useState<DigestTarget | null>(null);
  const [digest, setDigest] = useState<DigestEntry[] | null>(null);
  const [digestError, setDigestError] = useState('');
  const [digestLoading, setDigestLoading] = useState(false);
  const [captureBusyId, setCaptureBusyId] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoadError('');
    api.get<{ sources?: SourceFeed[]; max_sources?: number }>('/api/sources', { signal: controller.signal })
      .then(result => {
        if (controller.signal.aborted) return;
        setSources(Array.isArray(result.sources) ? result.sources : []);
        if (typeof result.max_sources === 'number') setMaxSources(result.max_sources);
      })
      .catch(cause => {
        if (controller.signal.aborted) return;
        setLoadError(errorMessage(cause, t('sourceFeeds.loadFailed')));
      });
    return () => controller.abort();
    // t is stable enough here; reloads are driven by loadAttempt.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadAttempt]);

  const create = async (event: React.FormEvent) => {
    event.preventDefault();
    if (busy || !url.trim()) return;
    setBusy(true); setFormError(''); setMessage('');
    try {
      const result = await api.post<{ source: SourceFeed }>('/api/sources', {
        body: { url: url.trim(), label: label.trim() || undefined },
      });
      setSources(previous => [result.source, ...(previous ?? [])]);
      setUrl(''); setLabel('');
      setMessage(t('sourceFeeds.created'));
    } catch (cause) {
      setFormError(errorMessage(cause, t('sourceFeeds.createFailed')));
    } finally { setBusy(false); }
  };

  const toggleEnabled = async (source: SourceFeed) => {
    setBusy(true); setFormError(''); setMessage('');
    try {
      const result = await api.patch<{ source: SourceFeed }>(
        `/api/sources/${encodeURIComponent(source.id)}`,
        { body: { enabled: !source.enabled } },
      );
      setSources(previous => (previous ?? []).map(row => row.id === source.id ? result.source : row));
    } catch (cause) {
      setFormError(errorMessage(cause, t('sourceFeeds.updateFailed')));
    } finally { setBusy(false); }
  };

  const remove = async (source: SourceFeed) => {
    setBusy(true); setFormError(''); setMessage('');
    try {
      await api.delete(`/api/sources/${encodeURIComponent(source.id)}`);
      setSources(previous => (previous ?? []).filter(row => row.id !== source.id));
      setConfirmDelete(null);
      if (expanded === source.id) setExpanded(null);
      setMessage(t('sourceFeeds.deletedMessage', { name: sourceName(source) }));
    } catch (cause) {
      setFormError(errorMessage(cause, t('sourceFeeds.deleteFailed')));
    } finally { setBusy(false); }
  };

  const checkNow = async (source: SourceFeed) => {
    setBusy(true); setFormError(''); setMessage('');
    try {
      const result = await api.post<{ source: SourceFeed; new: number; duplicate: number; error: string | null }>(
        `/api/sources/${encodeURIComponent(source.id)}/check`,
      );
      setSources(previous => (previous ?? []).map(row => row.id === source.id ? result.source : row));
      setMessage(result.error
        ? t('sourceFeeds.checkFailedStatus', { name: sourceName(source), error: result.error })
        : t('sourceFeeds.checkDone', { newCount: result.new, duplicateCount: result.duplicate }));
      if (expanded === source.id) await openDigest(source.id);
    } catch (cause) {
      setFormError(errorMessage(cause, t('sourceFeeds.checkFailed')));
    } finally { setBusy(false); }
  };

  const openDigest = useCallback(async (target: DigestTarget) => {
    if (expanded === target) { setExpanded(null); setDigest(null); return; }
    setExpanded(target); setDigest(null); setDigestError(''); setDigestLoading(true);
    try {
      const path = target === 'global' ? '/api/sources/digest' : `/api/sources/${encodeURIComponent(target)}/digest`;
      const result = await api.get<{ items?: DigestEntry[] }>(path);
      setDigest(Array.isArray(result.items) ? result.items : []);
    } catch (cause) {
      setDigestError(errorMessage(cause, t('sourceFeeds.digestLoadFailed')));
    } finally { setDigestLoading(false); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [expanded]);

  const captureEntry = async (entry: DigestEntry) => {
    setCaptureBusyId(entry.id); setDigestError('');
    try {
      await api.post(`/api/sources/entries/${encodeURIComponent(entry.id)}/capture`);
      setDigest(previous => (previous ?? []).map(
        row => row.id === entry.id ? { ...row, status: 'captured' } : row,
      ));
      setMessage(t('sourceFeeds.entryCaptured', { title: entry.title }));
    } catch (cause) {
      setDigestError(errorMessage(cause, t('sourceFeeds.entryCaptureFailed')));
    } finally { setCaptureBusyId(null); }
  };

  const atCap = (sources?.length ?? 0) >= maxSources;
  const expandedSource = sources?.find(row => row.id === expanded) ?? null;

  return <section className="source-feeds" aria-labelledby={`${id}-title`}>
    <h3 id={`${id}-title`}>{t('sourceFeeds.title')}</h3>
    <p>{t('sourceFeeds.intro')}</p>
    {sources === null
      ? loadError
        ? <button type="button" onClick={() => setLoadAttempt(a => a + 1)}>{t('sourceFeeds.reload')}</button>
        : <p role="status">{t('sourceFeeds.loading')}</p>
      : <>
        <form onSubmit={create}>
          <fieldset disabled={busy || atCap}>
            <legend>{t('sourceFeeds.newSource')}</legend>
            {atCap && <p>{t('sourceFeeds.capReached', { max: maxSources })}</p>}
            <label htmlFor={`${id}-url`}>{t('sourceFeeds.urlLabel')}</label>
            <input
              id={`${id}-url`} type="url" value={url} maxLength={2048} required
              placeholder="https://exemple.com/flux.xml"
              onChange={e => setUrl(e.target.value)}
            />
            <p>{t('sourceFeeds.urlHint')}</p>
            <label htmlFor={`${id}-label`}>{t('sourceFeeds.labelLabel')}</label>
            <input
              id={`${id}-label`} value={label} maxLength={120}
              placeholder={t('sourceFeeds.labelPlaceholder')}
              onChange={e => setLabel(e.target.value)}
            />
            <button type="submit" disabled={!url.trim() || busy || atCap}>
              {busy ? t('sourceFeeds.busy') : t('sourceFeeds.create')}
            </button>
          </fieldset>
        </form>

        <h4>{t('sourceFeeds.yourSources')}</h4>
        {sources.length === 0
          ? <p>{t('sourceFeeds.none')}</p>
          : <>
            <button type="button" disabled={busy} aria-expanded={expanded === 'global'} onClick={() => void openDigest('global')}>
              {t('sourceFeeds.globalDigest')}
            </button>
            <ul className="source-feeds__list">{sources.map(source => <li key={source.id} className="source-feeds__item">
              <strong>{sourceName(source)}</strong>
              <span> {source.enabled ? t('sourceFeeds.enabled') : t('sourceFeeds.disabled')}</span>
              {source.label && <div className="source-feeds__url">{source.url}</div>}
              <div>
                {source.last_checked_at
                  ? t('sourceFeeds.lastChecked', { date: new Date(source.last_checked_at).toLocaleString(i18n.language) })
                  : t('sourceFeeds.neverChecked')}
              </div>
              <div>{t('sourceFeeds.counts', { newCount: source.last_new_count, duplicateCount: source.last_duplicate_count })}</div>
              {source.last_check_error && <div role="alert">{t('sourceFeeds.lastErrorLabel', { error: source.last_check_error })}</div>}
              <div className="source-feeds__row">
                <button type="button" disabled={busy} onClick={() => void toggleEnabled(source)}>
                  {source.enabled
                    ? t('sourceFeeds.deactivate', { name: sourceName(source) })
                    : t('sourceFeeds.activate', { name: sourceName(source) })}
                </button>
                <button type="button" disabled={busy || !source.enabled} onClick={() => void checkNow(source)}>
                  {t('sourceFeeds.checkNow', { name: sourceName(source) })}
                </button>
                <button type="button" disabled={busy} aria-expanded={expanded === source.id} onClick={() => void openDigest(source.id)}>
                  {t('sourceFeeds.viewDigest', { name: sourceName(source) })}
                </button>
                {confirmDelete === source.id
                  ? <>
                    <span>{t('sourceFeeds.deleteWarning')}</span>
                    <button type="button" disabled={busy} onClick={() => void remove(source)}>
                      {t('sourceFeeds.confirmDelete', { name: sourceName(source) })}
                    </button>
                    <button type="button" disabled={busy} onClick={() => setConfirmDelete(null)}>
                      {t('sidebar.bulkCancel')}
                    </button>
                  </>
                  : <button type="button" disabled={busy} onClick={() => setConfirmDelete(source.id)}>
                    {t('sourceFeeds.delete', { name: sourceName(source) })}
                  </button>}
              </div>
            </li>)}</ul>
          </>}

        {expanded && <div className="source-feeds__digest">
          <h4>{expanded === 'global'
            ? t('sourceFeeds.globalDigest')
            : t('sourceFeeds.digestFor', { name: expandedSource ? sourceName(expandedSource) : '' })}</h4>
          {digestLoading
            ? <p role="status">{t('sourceFeeds.digestLoading')}</p>
            : digestError
              ? <p role="alert">{digestError}</p>
              : (digest ?? []).length === 0
                ? <p>{t('sourceFeeds.digestEmpty')}</p>
                : <ul className="source-feeds__entries">{(digest ?? []).map(entry => <li key={entry.id}>
                  <div className="source-feeds__entry-title">{entry.title}</div>
                  {entry.summary && <p>{entry.summary}</p>}
                  <div className="source-feeds__row">
                    {expanded === 'global' && entry.source_label && <span>{entry.source_label}</span>}
                    {entry.discovered_at && <span>{new Date(entry.discovered_at).toLocaleString(i18n.language)}</span>}
                    <span>{t(`sourceFeeds.entryStatus.${entry.status}`)}</span>
                    {entry.status === 'duplicate' && entry.duplicate_reason && (
                      <span>{t(`sourceFeeds.duplicateReason.${entry.duplicate_reason}`)}</span>
                    )}
                  </div>
                  <div className="source-feeds__row">
                    {entry.canonical_url && (
                      <a href={entry.canonical_url} target="_blank" rel="noreferrer">{t('sourceFeeds.entryOpen')}</a>
                    )}
                    {entry.status === 'new' && (
                      <button type="button" disabled={captureBusyId === entry.id} onClick={() => void captureEntry(entry)}>
                        {captureBusyId === entry.id ? t('sourceFeeds.entryCaptureBusy') : t('sourceFeeds.entryCapture')}
                      </button>
                    )}
                    {entry.status === 'captured' && <span>{t('sourceFeeds.entryCapturedBadge')}</span>}
                  </div>
                </li>)}</ul>}
        </div>}
      </>}
    {formError && <p role="alert">{formError}</p>}
    {message && <p role="status" aria-live="polite">{message}</p>}
  </section>;
}
