import React, { useState, useRef, useEffect } from 'react';
import { Check, CheckCircle, XCircle, AlertCircle, Loader, ChevronDown, ChevronUp } from 'lucide-react';
import { Trans, useTranslation } from 'react-i18next';
import AlcoveArch from './AlcoveArch';
import './OllamaSetup.scss';
import { apiFetch } from '../api/client';

interface Model {
  id: string;
  i18nKey: string;
  name: string;
  badgeColor: string;
  ram: string;
  size: string;
  recommended?: boolean;
}

const MODELS: Model[] = [
  {
    id: 'llama3.2',
    i18nKey: 'llama32',
    name: 'Llama 3.2 · 3B',
    badgeColor: '#534AB7',
    ram: '~3 GB RAM',
    size: '2.0 GB',
    recommended: true,
  },
  {
    id: 'llama3.2:1b',
    i18nKey: 'llama32_1b',
    name: 'Llama 3.2 · 1B',
    badgeColor: 'var(--ap-text2)',
    ram: '~1.5 GB RAM',
    size: '1.3 GB',
  },
  {
    id: 'qwen2.5',
    i18nKey: 'qwen25',
    name: 'Qwen 2.5 · 7B',
    badgeColor: 'var(--ap-text2)',
    ram: '~6 GB RAM',
    size: '4.7 GB',
  },
  {
    id: 'mistral',
    i18nKey: 'mistral',
    name: 'Mistral · 7B',
    badgeColor: 'var(--ap-text2)',
    ram: '~5 GB RAM',
    size: '4.1 GB',
  },
  {
    id: 'gemma2:2b',
    i18nKey: 'gemma2_2b',
    name: 'Gemma 2 · 2B',
    badgeColor: 'var(--ap-text2)',
    ram: '~2 GB RAM',
    size: '1.6 GB',
  },
  {
    id: 'llama3.1:8b',
    i18nKey: 'llama31_8b',
    name: 'Llama 3.1 · 8B',
    badgeColor: 'var(--ap-text2)',
    ram: '~8 GB RAM',
    size: '4.7 GB',
  },
];

interface LogLine {
  kind: string;
  msg: string;
}

interface Props {
  onDone: () => void;
}

export default function OllamaSetup({ onDone }: Props) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState<string>('llama3.2');
  const [installing, setInstalling] = useState(false);
  const [logs, setLogs] = useState<LogLine[]>([]);
  const [done, setDone] = useState(false);
  const [error, setError] = useState(false);
  const [showLogs, setShowLogs] = useState(false);
  const logRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (logRef.current) {
      logRef.current.scrollTop = logRef.current.scrollHeight;
    }
  }, [logs]);

  const handleInstall = async () => {
    setInstalling(true);
    setLogs([]);
    setDone(false);
    setError(false);
    setShowLogs(true);

    const ctrl = new AbortController();
    abortRef.current = ctrl;

    try {
      const resp = await apiFetch('/api/ai/setup', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model: selected }),
        signal: ctrl.signal,
      });

      const reader = resp.body!.getReader();
      const decoder = new TextDecoder();
      let buf = '';

      while (true) {
        const { done: rdone, value } = await reader.read();
        if (rdone) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split('\n');
        buf = lines.pop() ?? '';
        for (const line of lines) {
          if (!line.startsWith('data: ')) continue;
          const payload = line.slice(6);
          if (payload === '[DONE]') break;
          try {
            const event: LogLine = JSON.parse(payload);
            if (event.kind === 'done') {
              setDone(true);
            } else if (event.kind === 'error') {
              setError(true);
              setLogs(prev => [...prev, event]);
            } else {
              setLogs(prev => [...prev, event]);
            }
          } catch { /* skip */ }
        }
      }
    } catch (e: unknown) {
      if ((e as Error)?.name !== 'AbortError') {
        setError(true);
        setLogs(prev => [...prev, { kind: 'error', msg: t('ollamaSetup.networkError', { message: (e as Error).message }) }]);
      }
    } finally {
      setInstalling(false);
    }
  };

  const selectedModel = MODELS.find(m => m.id === selected)!;

  return (
    <div className="ollama-setup">
      {/* Header */}
      <div className="ollama-setup__hero">
        <div className="ollama-setup__logo"><AlcoveArch size={26} /></div>
        <h2 className="ollama-setup__title">{t('ollamaSetup.title')}</h2>
        <p className="ollama-setup__sub">
          <Trans i18nKey="ollamaSetup.subtitle" components={{ strong: <strong /> }} />
        </p>
      </div>

      {!done ? (
        <>
          {/* Model picker */}
          <div className="ollama-setup__section-label">{t('ollamaSetup.chooseModel')}</div>
          <div className="ollama-setup__models">
            {MODELS.map(m => (
              <button
                key={m.id}
                className={`ollama-setup__model-card${selected === m.id ? ' ollama-setup__model-card--selected' : ''}`}
                onClick={() => setSelected(m.id)}
                disabled={installing}
              >
                <div className="ollama-setup__model-top">
                  <span className="ollama-setup__model-name">{m.name}</span>
                  <span className="ollama-setup__model-badge" style={{ color: m.badgeColor }}>
                    {t(`ollamaSetup.models.${m.i18nKey}.badge`)}
                  </span>
                </div>
                <div className="ollama-setup__model-meta">
                  <span>{m.ram}</span>
                  <span>·</span>
                  <span>{m.size}</span>
                </div>
                <div className="ollama-setup__model-desc">{t(`ollamaSetup.models.${m.i18nKey}.desc`)}</div>
              </button>
            ))}
          </div>

          {/* Install button */}
          <div className="ollama-setup__action">
            <button
              className="ollama-setup__install-btn"
              onClick={handleInstall}
              disabled={installing}
            >
              {installing
                ? <><Loader size={15} className="ollama-setup__spin" /> {t('ollamaSetup.installing')}</>
                : <>{t('ollamaSetup.install', { name: selectedModel.name })}</>
              }
            </button>
          </div>

          {/* Progress logs */}
          {showLogs && logs.length > 0 && (
            <div className="ollama-setup__logs-section">
              <button
                className="ollama-setup__logs-toggle"
                onClick={() => setShowLogs(v => !v)}
              >
                {t('ollamaSetup.details')} {showLogs ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
              </button>
              <div className="ollama-setup__logs" ref={logRef}>
                {logs.map((l, i) => (
                  <div key={i} className={`ollama-setup__log ollama-setup__log--${l.kind}`}>
                    {l.kind === 'step' && <span className="ollama-setup__log-icon">›</span>}
                    {l.kind === 'success' && <CheckCircle size={11} />}
                    {l.kind === 'error' && <XCircle size={11} />}
                    {l.kind === 'warn' && <AlertCircle size={11} />}
                    <span>{l.msg}</span>
                  </div>
                ))}
                {installing && (
                  <div className="ollama-setup__log ollama-setup__log--loading">
                    <Loader size={11} className="ollama-setup__spin" />
                    <span>{t('ollamaSetup.inProgress')}</span>
                  </div>
                )}
              </div>
            </div>
          )}
        </>
      ) : (
        /* Success screen */
        <div className="ollama-setup__success">
          <div className="ollama-setup__success-icon"><Check size={20} aria-hidden="true" /></div>
          <div className="ollama-setup__success-title">{t('ollamaSetup.readyTitle')}</div>
          <div className="ollama-setup__success-sub">
            <Trans
              i18nKey="ollamaSetup.readySubtitle"
              values={{ name: selectedModel.name }}
              components={{ strong: <strong />, br: <br />, code: <code /> }}
            />
          </div>
          <button className="ollama-setup__install-btn" onClick={onDone}>
            {t('ollamaSetup.openAssistant')}
          </button>
        </div>
      )}
    </div>
  );
}
