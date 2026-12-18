/**
 * AI transparency marking (#255), shared by the AIPanel (chat + RAG tabs)
 * and the full-page ChatView:
 * - AiInteractionNotice: always-visible banner saying the user is talking
 *   to an AI, which model answers, and that answers must be reviewed.
 * - AiProvenanceLine: per-answer marking under each assistant message —
 *   generated-by-AI label, model/provider, timestamp, cited-source count
 *   and generation id when known. Fields the client does not know (e.g.
 *   answers persisted before provenance existed) are stated as not
 *   recorded, never invented. No compliance claim is made anywhere here.
 */
import React from 'react';
import { useTranslation } from 'react-i18next';
import { Bot } from 'lucide-react';
import type { Message } from '../lib/chatTypes';

export function AiInteractionNotice({ model }: { model?: string }) {
  const { t } = useTranslation();
  return (
    <div className="ai-transparency-notice" role="note">
      <Bot size={12} aria-hidden />
      <span>
        {model
          ? t('ai.transparencyNotice', { model })
          : t('ai.transparencyNoticeNoModel')}
      </span>
    </div>
  );
}

export function AiProvenanceLine({ msg }: { msg: Message }) {
  const { t, i18n } = useTranslation();
  if (msg.role !== 'assistant' || !msg.content.trim()) return null;
  const prov = msg.provenance;
  const parts: string[] = [t('ai.generatedByAi')];
  if (prov?.model) {
    parts.push(prov.provider ? `${prov.model} (${prov.provider})` : prov.model);
  } else if (prov?.provider) {
    parts.push(prov.provider);
  }
  if (prov?.generatedAt) {
    const d = new Date(prov.generatedAt);
    if (!Number.isNaN(d.getTime())) {
      parts.push(d.toLocaleString(i18n.language, {
        dateStyle: 'medium', timeStyle: 'short',
      }));
    }
  }
  if (msg.sources && msg.sources.length > 0) {
    parts.push(t('ai.provenanceSources', { count: msg.sources.length }));
  }
  if (prov?.generationId) {
    parts.push(t('ai.provenanceId', { id: prov.generationId.slice(0, 8) }));
  }
  if (!prov) parts.push(t('ai.provenanceDetailsUnknown'));
  return (
    <div
      className="ai-msg__provenance"
      title={prov?.generationId
        ? t('ai.provenanceId', { id: prov.generationId })
        : undefined}
    >
      {parts.join(' · ')}
    </div>
  );
}
