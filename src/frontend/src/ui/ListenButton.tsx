/**
 * Listen Mode controls (chantier #13 + lot D) — reads a pad / summary aloud
 * via the browser speechSynthesis (see lib/tts.ts for chunking). Sober by
 * design: play/pause, stop, rate, and chunk progress, nothing else.
 * `getText` is called lazily on click.
 */
import { useState, useEffect, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { ListMusic, Volume2, Pause, Play, Square } from 'lucide-react';
import {
  speak, pauseTTS, resumeTTS, stopTTS, setTTSRate,
  getTTSState, getTTSProgress, onTTSStateChange, isTTSSupported,
  TTSState, TTSProgress,
} from '../lib/tts';
import { RATES } from '../lib/listenQueue';
import './ListenButton.scss';

interface Props {
  getText: () => string;
  lang: string;
  padId?: string;
  className?: string;
}

export default function ListenButton({ getText, lang, className, padId }: Props) {
  const { t } = useTranslation();
  const [state, setState] = useState<TTSState>(getTTSState());
  const [progress, setProgress] = useState<TTSProgress>(getTTSProgress());
  // Whether THIS button instance drives playback — TTS state is global
  // (one utterance at a time app-wide), so another pad's button must not
  // show "playing" just because this one started it.
  const [unavailable, setUnavailable] = useState(false);
  const [isMine, setIsMine] = useState(false);

  useEffect(() => onTTSStateChange((s, p) => {
    setState(s);
    setProgress(p);
    if (s === 'idle') setIsMine(false);
  }), []);

  const handleClick = useCallback(() => {
    if (isMine && state === 'playing') { pauseTTS(); return; }
    if (isMine && state === 'paused') { resumeTTS(); return; }
    const text = getText();
    if (!text.trim()) return;
    const started = speak(text, lang, { error: () => setUnavailable(true) });
    setUnavailable(!started);
    setIsMine(started);
  }, [isMine, state, getText, lang]);

  if (!isTTSSupported()) return null;

  const active = isMine && state !== 'idle';
  const icon = active && state === 'playing' ? <Pause size={12} /> : active ? <Play size={12} /> : <Volume2 size={12} />;
  const label = active && state === 'playing' ? t('ai.listenPause') : t('ai.listen');

  return (
    <span className="listen-mode">
      <button className={className ?? 'document-pad__toolbar-btn'} onClick={handleClick} title={label}>
        {icon} {label}
      </button>
      {unavailable && <span role="status">{t('listenQueue.voice')}</span>}
      {padId && (
        <button className="document-pad__toolbar-btn" aria-label={t('listenQueue.title')} title={t('listenQueue.title')}
          onClick={() => window.dispatchEvent(new CustomEvent('alcove:listen', { detail: padId }))}>
          <ListMusic size={16} />
        </button>
      )}
      {active && (
        <>
          <span className="listen-mode__progress" title={t('ai.listenProgress')}>
            {progress.chunk}/{progress.total}
          </span>
          <span className="listen-mode__rates" role="group" aria-label={t('ai.listenRate')}>
            {RATES.map(r => (
              <button
                key={r}
                className={`listen-mode__rate${progress.rate === r ? ' listen-mode__rate--on' : ''}`}
                onClick={() => setTTSRate(r)}
                title={t('ai.listenRate')}
              >
                {r}×
              </button>
            ))}
          </span>
          <button
            className="listen-mode__stop"
            onClick={() => { stopTTS(); setIsMine(false); }}
            title={t('ai.listenStop')}
            aria-label={t('ai.listenStop')}
          >
            <Square size={10} />
          </button>
        </>
      )}
    </span>
  );
}
