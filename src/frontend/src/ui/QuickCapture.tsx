import React, { useState, useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { X, Zap } from 'lucide-react';
import { api } from '../api/client';
import './QuickCapture.scss';

interface Props {
  scratchPadId: string | null;
  onClose: () => void;
}

export default function QuickCapture({ scratchPadId, onClose }: Props) {
  const { t, i18n } = useTranslation();
  const [text, setText] = useState('');
  const [status, setStatus] = useState<'idle' | 'saving' | 'saved'>('idle');
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    textareaRef.current?.focus();
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', h);
    return () => window.removeEventListener('keydown', h);
  }, [onClose]);

  const save = async () => {
    if (!text.trim()) { onClose(); return; }
    setStatus('saving');
    try {
      if (scratchPadId) {
        const data = await api.get<{ data?: { content?: string } }>(`/api/pad/${scratchPadId}`);
        const current: string = data?.data?.content || '';
        const stamp = new Date().toLocaleString(i18n.language, { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
        const appended = current
          ? `${current}\n\n---\n*${stamp}*\n\n${text.trim()}`
          : `*${stamp}*\n\n${text.trim()}`;
        await api.put(`/api/pad/${scratchPadId}/doc`, {
          body: { content: appended, format: 'markdown' },
        });
      }
      setStatus('saved');
      setTimeout(onClose, 600);
    } catch {
      setStatus('idle');
    }
  };

  return (
    <div className="qc__backdrop" onClick={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="qc__panel" role="dialog" aria-modal="true" aria-label={t('quickCapture.title')}>
        <div className="qc__header">
          <span className="qc__header-title"><Zap size={13} /> {t('quickCapture.title')}</span>
          <button className="qc__close" onClick={onClose} aria-label={t('common.close')}><X size={14} /></button>
        </div>
        <textarea
          ref={textareaRef}
          className="qc__textarea"
          aria-label={t('quickCapture.placeholder')}
          placeholder={t('quickCapture.placeholder')}
          value={text}
          onChange={e => setText(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); save(); } }}
          rows={5}
        />
        <div className="qc__footer">
          <span className="qc__hint">
            {scratchPadId ? t('quickCapture.addedToScratch') : t('quickCapture.noScratch')}
          </span>
          <button
            className={`qc__save-btn${status === 'saved' ? ' qc__save-btn--ok' : ''}`}
            onClick={save}
            disabled={status === 'saving' || !scratchPadId}
          >
            {status === 'saving' ? '…' : status === 'saved' ? t('common.saved') : t('common.save')}
          </button>
        </div>
      </div>
    </div>
  );
}
