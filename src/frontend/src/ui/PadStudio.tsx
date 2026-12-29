import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { apiFetch } from '../api/client';
import { downloadText } from '../lib/exportUtils';
import { studio, type Source } from '../lib/studio';
import { localVoice, speak, stopTTS } from '../lib/tts';
import './PadStudio.scss';

async function read(id: string): Promise<Source> {
  const response = await apiFetch('/api/ai/cited-summary/' + encodeURIComponent(id) + '/source',
    { credentials: 'include', cache: 'no-store' });
  if (!response.ok) throw new Error();
  const data = await response.json();
  if (data.id !== id || typeof data.content !== 'string' || typeof data.title !== 'string') throw new Error();
  return data;
}

export default function PadStudio({ padId }: { padId: string }) {
  const { t, i18n } = useTranslation();
  const dialog = useRef<HTMLDialogElement>(null);
  const request = useRef(0);
  const listening = useRef(false);
  const [snapshot, setSnapshot] = useState<{ source: Source; date: string }>();
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const stop = () => {
    if (listening.current) stopTTS();
    listening.current = false;
  };
  useEffect(() => () => { request.current++; stop(); }, []);
  const result = snapshot && studio(snapshot.source, {
    intro: t('studio.intro'), key: t('studio.key'), end: t('studio.end'),
    figures: t('studio.figures'), line: t('studio.line'), slides: t('studio.slides'), info: t('studio.info'),
  }, snapshot.date);

  async function run(action: 'open' | 'play' | 'script' | 'info' | 'slides') {
    const token = ++request.current;
    setBusy(true);
    setMessage('');
    try {
      const source = await read(padId);
      if (token !== request.current) return;
      if (action === 'open') {
        setSnapshot({ source, date: new Date().toISOString() });
        return;
      }
      if (!snapshot || !result || source.content !== snapshot.source.content ||
          source.title !== snapshot.source.title || source.truncated !== snapshot.source.truncated) throw new Error();
      if (action === 'play') {
        const voice = localVoice(i18n.language);
        if (!voice) return setMessage(t('studio.noVoice'));
        listening.current = true;
        speak(result.speech, i18n.language, { voice });
      } else if (action === 'script') {
        downloadText(result.script, 'Alcove-script.txt', 'text/plain');
      } else {
        downloadText(result.html(action === 'slides'), 'Alcove-' + action + '.html', 'text/html');
      }
    } catch {
      if (token !== request.current) return;
      stop();
      setSnapshot(undefined);
      setMessage(t('studio.error'));
    } finally {
      if (token === request.current) setBusy(false);
    }
  }

  return <>
    <button className="studio-open" type="button" onClick={() => {
      dialog.current?.showModal();
      void run('open');
    }}>{t('studio.title')}</button>
    <dialog className="pad-studio" ref={dialog} aria-label={t('studio.title')} onClose={() => {
      request.current++;
      stop();
      setSnapshot(undefined);
    }}>
      <header><h2>{t('studio.title')}</h2>
        <button onClick={() => dialog.current?.close()}>{t('studio.close')}</button>
      </header>
      <p role="status">{busy ? t('studio.loading') : message}</p>
      {result && <>
        <small>{result.origin}</small>
        <p>{t('studio.limit')}</p>
        {!result.segments.length ? <p>{t('studio.empty')}</p> : <>
          <div className="studio-actions">
            {(['script', 'info', 'slides'] as const).map(kind =>
              <button key={kind} disabled={busy} onClick={() => void run(kind)}>
                {t('studio.' + kind)} ↓ {kind === 'script' ? 'TXT' : 'HTML'}
              </button>)}
          </div>
          <h3>{t('studio.voice')}</h3>
          <div className="studio-actions">
            <button disabled={busy} onClick={() => void run('play')}>{t('studio.play')}</button>
            <button onClick={stop} disabled={busy}>{t('studio.stop')}</button>
          </div>
          {result.segments.map(s => <blockquote key={s.line}>
            <strong>{s.label} · {s.citation}</strong>
            <p>« {s.quote} »</p>
          </blockquote>)}
        </>}
      </>}
    </dialog>
  </>;
}
