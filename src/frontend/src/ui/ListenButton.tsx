/**
 * Listen Mode controls (chantier #13 + lot D) — reads a pad / summary aloud
 * via the browser speechSynthesis (see lib/tts.ts for chunking). Sober by
 * design: play/pause, stop, rate, and chunk progress, nothing else.
 * `getText` is called lazily on click.
 */
import React, { useState, useEffect, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { Volume2, Pause, Play, Square } from 'lucide-react';
import {
  speak, pauseTTS, resumeTTS, stopTTS, setTTSRate,
  getTTSState, getTTSProgress, onTTSStateChange, isTTSSupported,
  TTSState, TTSProgress,
} from '../lib/tts';
import './ListenButton.scss';

interface Props {
  getText: () => string;
  lang: 'fr' | 'en';
  className?: string;
}

const RATES = [0.75, 1, 1.25, 1.5];

export default function ListenButton({ getText, lang, className }: Props) {
  const { t } = useTranslation();
  const [state, setState] = useState<TTSState>(getTTSState());
  const [progress, setProgress] = useState<TTSProgress>(getTTSProgress());
  // Whether THIS button instance drives playback — TTS state is global
  // (one utterance at a time app-wide), so another pad's button must not
  // show "playing" just because this one started it.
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
    speak(text, lang);
    setIsMine(true);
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
