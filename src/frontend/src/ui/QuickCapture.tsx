import React, { useState, useRef } from 'react';
import { useModalKeyboard } from '../hooks/useModalKeyboard';
import { useTranslation } from 'react-i18next';
import { X, Zap } from 'lucide-react';
import { api, ApiError } from '../api/client';
import './QuickCapture.scss';

interface Props {
  scratchPadId: string | null;
  onClose: () => void;
  /** Called with the pad id when POST /api/pad/scratch had to
   *  get-or-create it, so the shell can refresh its pad list and the
   *  Scratch tab appears without a reload. */
  onScratchEnsured?: (padId: string) => void;
}

interface ScratchPadResponse {
  id: string;
}

interface PadDocResponse {
  // GET /api/pad/{id} returns the document payload directly
  // ({ content, format, updated_at }); older shapes nested it under
  // `data`. Accept both so an append never starts from a phantom
  // empty document and overwrites what is already captured.
  content?: string;
  updated_at?: string | null;
  data?: { content?: string; updated_at?: string | null };
}

const MAX_APPEND_ATTEMPTS = 3;

export default function QuickCapture({ scratchPadId, onClose, onScratchEnsured }: Props) {
  const { t, i18n } = useTranslation();
  const [text, setText] = useState('');
  const [status, setStatus] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  // Resolved once POST /api/pad/scratch has created (or found) the
  // pad, so a retry after an error reuses it instead of re-ensuring.
  const [resolvedScratchId, setResolvedScratchId] = useState<string | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  // Contrat modal partagé : Échap ferme cette surface seule, Tab
  // piégé, focus restauré à l'ouvreur.
  useModalKeyboard(panelRef, onClose, textareaRef);

  const appendToScratch = async (padId: string, note: string) => {
    const stamp = new Date().toLocaleString(i18n.language, { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
    // Compare-and-swap on updated_at: if another device captured in
    // between, the PUT answers 409 and we refetch + re-append on top
    // of the fresh content instead of clobbering it.
    for (let attempt = 0; attempt < MAX_APPEND_ATTEMPTS; attempt += 1) {
      const data = await api.get<PadDocResponse>(`/api/pad/${padId}`);
      const current: string = data?.content ?? data?.data?.content ?? '';
      const expectedUpdatedAt = data?.updated_at ?? data?.data?.updated_at ?? undefined;
      const appended = current
        ? `${current}\n\n---\n*${stamp}*\n\n${note}`
        : `*${stamp}*\n\n${note}`;
      try {
        await api.put(`/api/pad/${padId}/doc`, {
          body: {
            content: appended,
            format: 'markdown',
            ...(expectedUpdatedAt ? { expected_updated_at: expectedUpdatedAt } : {}),
          },
        });
        return;
      } catch (error) {
        const conflict = error instanceof ApiError && error.status === 409;
        if (!conflict || attempt === MAX_APPEND_ATTEMPTS - 1) throw error;
      }
    }
  };

  const save = async () => {
    const note = text.trim();
    if (!note) { onClose(); return; }
    if (status === 'saving' || status === 'saved') return;
    setStatus('saving');
    try {
      let padId = scratchPadId ?? resolvedScratchId;
      if (!padId) {
        // No scratch tab is known (Keycloak accounts created before
        // the login ensure, or the scratch was trashed): the backend
        // get-or-create is idempotent, so asking is always safe.
        const scratch = await api.post<ScratchPadResponse>('/api/pad/scratch');
        if (!scratch?.id) throw new Error('Scratch pad creation returned no id');
        padId = scratch.id;
        setResolvedScratchId(padId);
        onScratchEnsured?.(padId);
      }
      await appendToScratch(padId, note);
      setStatus('saved');
      setTimeout(onClose, 600);
    } catch {
      // Honest failure: keep the panel open with the text intact so
      // the note is never silently lost; the user can retry as-is.
      setStatus('error');
      textareaRef.current?.focus();
    }
  };

  const knownScratchId = scratchPadId ?? resolvedScratchId;

  return (
    <div className="qc__backdrop" onClick={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="qc__panel" ref={panelRef} role="dialog" aria-modal="true" aria-label={t('quickCapture.title')}>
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
          onChange={e => { setText(e.target.value); if (status === 'error') setStatus('idle'); }}
          onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); save(); } }}
          rows={5}
        />
        <div className="qc__footer">
          <span
            className={`qc__hint${status === 'error' ? ' qc__hint--error' : ''}`}
            role={status === 'error' ? 'alert' : undefined}
          >
            {status === 'error'
              ? t('quickCapture.saveFailed')
              : knownScratchId
                ? t('quickCapture.addedToScratch')
                : t('quickCapture.willCreateScratch')}
          </span>
          <button
            className={`qc__save-btn${status === 'saved' ? ' qc__save-btn--ok' : ''}`}
            onClick={save}
            disabled={status === 'saving' || status === 'saved'}
          >
            {status === 'saving' ? '…' : status === 'saved' ? t('common.saved') : t('common.save')}
          </button>
        </div>
      </div>
    </div>
  );
}
