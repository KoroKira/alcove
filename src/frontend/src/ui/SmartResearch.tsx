import React, { useState } from 'react';
import { X, Telescope, Loader2, CheckCircle, Search, AlertCircle } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import './AddFromLink.scss';
import { apiFetch } from '../api/client';
import { aiOutputProvenanceMarkdown, type AiProvenance } from '../lib/chatTypes';

interface Props {
  onClose: () => void;
  onCreated: (id: string) => void;
}

interface ResearchResult {
  content: string;
  sources_md: string;
  sources: { idx: number; title: string; url: string }[];
  intent?: string;
  subquestions?: string[];
  provenance?: AiProvenance;
}

// Consume the /api/research SSE stream: forward progress, return the result.
async function runResearch(
  topic: string, lang: string, length: string, depth: number, onProgress: (msg: string) => void,
): Promise<ResearchResult | null> {
  const resp = await apiFetch('/api/research', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ topic, lang, length, depth }),
  });
  const reader = resp.body!.getReader();
  const dec = new TextDecoder();
  let buf = '', result: ResearchResult | null = null, err: string | null = null;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const lines = buf.split('\n'); buf = lines.pop() || '';
    for (const line of lines) {
      if (!line.startsWith('data: ')) continue;
      const d = line.slice(6);
      if (d === '[DONE]') continue;
      try {
        const o = JSON.parse(d);
        if (o.kind === 'progress' && o.msg) onProgress(o.msg);
        else if (o.kind === 'document') result = o as ResearchResult;
        else if (o.kind === 'error') err = o.error;
      } catch { /* ignore */ }
    }
  }
  if (err) throw new Error(err);
  return result;
}

export default function SmartResearch({ onClose, onCreated }: Props) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language.startsWith('fr') ? 'fr' : 'en';

  const [topic, setTopic] = useState('');
  const [length, setLength] = useState<'short' | 'long'>('long');
  const [depth, setDepth] = useState<1 | 2 | 3>(1);
  const [step, setStep] = useState<'input' | 'processing' | 'done'>('input');
  const [logs, setLogs] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const log = (s: string) => setLogs(l => [...l, s]);

  const run = async () => {
    const topicText = topic.trim();
    if (!topicText) return;
    setStep('processing');
    setLogs([]);
    setError(null);
    try {
      const res = await runResearch(topicText, lang, length, depth, log);
      if (!res || !res.content) throw new Error(t('smartResearch.noSynthesis'));

      const date = new Date().toLocaleDateString(i18n.language);
      const header = `${t('smartResearch.noteHeader', { date, count: res.sources.length })}${res.intent ? `\n> ${res.intent}` : ''}`;
      const content = [`# ${t('smartResearch.noteTitle', { topic: topicText })}`, header, res.content, `${t('smartResearch.sourcesHeading')}\n\n${res.sources_md}`].join('\n\n')
        + aiOutputProvenanceMarkdown(res.provenance);

      log(t('smartResearch.creatingNote'));
      const cr = await apiFetch('/api/pad/new', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pad_type: 'document', display_name: t('smartResearch.noteTitle', { topic: topicText }).slice(0, 100) }),
      });
      if (!cr.ok) throw new Error(t('smartResearch.createNoteFailed'));
      const padId = (await cr.json()).id;
      await apiFetch(`/api/pad/${padId}/doc`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content, format: 'markdown' }),
      });

      log(t('smartResearch.autoTags'));
      try {
        const { suggestTags } = await import('../lib/aiPrompts');
        const model = localStorage.getItem('pad-ws-ai-model') || 'llama3.2';
        const tags = await suggestTags(model, res.content, topicText, lang);
        if (tags.length) {
          await apiFetch(`/api/pad/${padId}/tags`, {
            method: 'PUT', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ tags }),
          });
        }
      } catch { /* non-blocking */ }

      log(t('smartResearch.ragIndexing'));
      try {
        const { indexPad } = await import('../lib/rag');
        await indexPad(padId);
      } catch { /* non-blocking — user can retry via "Réindexer tout" */ }

      log(t('smartResearch.doneLog'));
      setStep('done');
      onCreated(padId);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setStep('input');
    }
  };

  return (
    <div className="addlink__backdrop" onClick={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="addlink__panel" role="dialog">
        <div className="addlink__header">
          <span className="addlink__title"><Telescope size={14} /> {t('smartResearch.title')}</span>
          <button className="addlink__close" onClick={onClose} aria-label={t('smartResearch.close')}><X size={14} /></button>
        </div>

        {step === 'input' && (
          <div className="addlink__body">
            <label className="addlink__label">{t('smartResearch.topicLabel')}</label>
            <textarea
              className="addlink__input"
              rows={3}
              autoFocus
              placeholder={t('smartResearch.topicPlaceholder')}
              aria-label={t('smartResearch.topicLabel')}
              value={topic}
              onChange={e => setTopic(e.target.value)}
              onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && topic.trim()) run(); }}
            />
            <label className="addlink__label">{t('smartResearch.depth')}</label>
            <div className="addlink__seg">
              <button className={`addlink__seg-btn${depth === 1 ? ' addlink__seg-btn--on' : ''}`} onClick={() => setDepth(1)}>{t('smartResearch.depthQuick')}</button>
              <button className={`addlink__seg-btn${depth === 2 ? ' addlink__seg-btn--on' : ''}`} onClick={() => setDepth(2)}>{t('smartResearch.depthThorough')}</button>
              <button className={`addlink__seg-btn${depth === 3 ? ' addlink__seg-btn--on' : ''}`} onClick={() => setDepth(3)}>{t('smartResearch.depthExhaustive')}</button>
            </div>

            <label className="addlink__label">{t('smartResearch.length')}</label>
            <div className="addlink__seg">
              <button className={`addlink__seg-btn${length === 'short' ? ' addlink__seg-btn--on' : ''}`} onClick={() => setLength('short')}>{t('smartResearch.lengthShort')}</button>
              <button className={`addlink__seg-btn${length === 'long' ? ' addlink__seg-btn--on' : ''}`} onClick={() => setLength('long')}>{t('smartResearch.lengthDetailed')}</button>
            </div>
            <div className="addlink__hint-row">
              {t('smartResearch.hint')}
            </div>
            {error && <div className="addlink__error"><AlertCircle size={12} /> {error}</div>}
            <div className="addlink__footer">
              <button className="addlink__primary" disabled={!topic.trim()} onClick={run}>
                <Search size={14} /> {t('smartResearch.search')}
              </button>
            </div>
          </div>
        )}

        {(step === 'processing' || step === 'done') && (
          <div className="addlink__body">
            <div className="addlink__logs">
              {logs.map((l, i) => (
                <div key={i} className="addlink__log">
                  {i === logs.length - 1 && step === 'processing'
                    ? <Loader2 size={12} className="addlink__spin" />
                    : <CheckCircle size={12} className="addlink__log-ok" />}
                  {l}
                </div>
              ))}
            </div>
            {step === 'done' && (
              <div className="addlink__footer">
                <span className="addlink__done-msg">{t('smartResearch.noteCreated')}</span>
                <button className="addlink__primary" onClick={onClose}>{t('smartResearch.open')}</button>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
