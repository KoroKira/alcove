/**
 * AI transparency marking (#255), shared by the AIPanel (chat + RAG tabs),
 * the full-page ChatView and every other generated-output surface
 * (flashcards/quiz, suggested tags/links/entities, research notes):
 * - AiInteractionNotice: always-visible banner saying the user is talking
 *   to an AI, which model answers, and that answers must be reviewed.
 * - AiProvenanceLine: per-answer marking under each assistant message —
 *   generated-by-AI label, model/provider, timestamp, active persona
 *   (#504, defaults to "Default" when unrecorded), cited-source count,
 *   generation id and the traceable human-review state when known, with
 *   a mark/unmark action when the caller can persist it.
 * - AiOutputMark: the same discreet line for non-chat generated outputs.
 * Fields the client does not know (e.g. outputs persisted before
 * provenance existed) are stated as not recorded, never invented.
 * No compliance claim is made anywhere here.
 */
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { Bot, Check } from 'lucide-react';
import type { AiProvenance, Message } from '../lib/chatTypes';
import './AiTransparency.scss';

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

function formatWhen(iso: string | undefined, language: string): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleString(language, { dateStyle: 'medium', timeStyle: 'short' });
}

function provenanceParts(
  prov: AiProvenance | undefined,
  t: TFunction,
  language: string,
): string[] {
  const parts: string[] = [];
  if (prov?.model) {
    parts.push(prov.provider ? `${prov.model} (${prov.provider})` : prov.model);
  } else if (prov?.provider) {
    parts.push(prov.provider);
  }
  const when = formatWhen(prov?.generatedAt, language);
  if (when) parts.push(when);
  // Persona (#504): only stated when actually recorded — most non-chat
  // generated outputs (flashcards, quiz, suggested tags…) never set one,
  // so inferring "Default" here would claim knowledge the client doesn't
  // have, unlike the chat-specific AiProvenanceLine below.
  if (prov?.personaName) parts.push(t('ai.provenancePersona', { persona: prov.personaName }));
  if (prov?.generationId) {
    parts.push(t('ai.provenanceId', { id: prov.generationId.slice(0, 8) }));
  }
  if (!prov) parts.push(t('ai.provenanceDetailsUnknown'));
  return parts;
}

export function AiOutputMark({ provenance }: { provenance?: AiProvenance | undefined }) {
  const { t, i18n } = useTranslation();
  const parts = [t('ai.generatedOutput'), ...provenanceParts(provenance, t, i18n.language)];
  return (
    <div
      className="ai-msg__provenance ai-output-mark"
      title={provenance?.generationId
        ? t('ai.provenanceId', { id: provenance.generationId })
        : undefined}
    >
      <Bot size={11} aria-hidden /> {parts.join(' · ')}
    </div>
  );
}

export function AiProvenanceLine({ msg, onMarkReviewed }: {
  msg: Message;
  /** Persist the human-review trace; absent = display only (e.g. the
   *  conversation is not saved yet, so there is nothing to stamp). */
  onMarkReviewed?: (reviewed: boolean) => void;
}) {
  const { t, i18n } = useTranslation();
  if (msg.role !== 'assistant' || !msg.content.trim()) return null;
  const prov = msg.provenance;
  const parts: string[] = [t('ai.generatedByAi')];
  if (prov?.model) {
    parts.push(prov.provider ? `${prov.model} (${prov.provider})` : prov.model);
  } else if (prov?.provider) {
    parts.push(prov.provider);
  }
  const when = formatWhen(prov?.generatedAt, i18n.language);
  if (when) parts.push(when);
  // Persona used for this answer (#504), visible in the conversation
  // itself: absent personaName = the Default persona (no addendum).
  if (prov) parts.push(t('ai.provenancePersona', { persona: prov.personaName || t('ai.personaDefaultName') }));
  if (msg.sources && msg.sources.length > 0) {
    parts.push(t('ai.provenanceSources', { count: msg.sources.length }));
  }
  if (prov?.generationId) {
    parts.push(t('ai.provenanceId', { id: prov.generationId.slice(0, 8) }));
  }
  if (!prov) parts.push(t('ai.provenanceDetailsUnknown'));
  const reviewedWhen = formatWhen(prov?.reviewedAt, i18n.language);
  const reviewed = Boolean(prov?.reviewedAt);
  return (
    <div
      className="ai-msg__provenance"
      title={prov?.generationId
        ? t('ai.provenanceId', { id: prov.generationId })
        : undefined}
    >
      <span>{parts.join(' · ')}</span>
      {reviewed && (
        <span className="ai-msg__reviewed">
          {' · '}<Check size={11} aria-hidden />{' '}
          {t('ai.reviewedBy', {
            name: prov?.reviewedBy || t('ai.reviewedUnknown'),
            date: reviewedWhen ?? '',
          })}
        </span>
      )}
      {onMarkReviewed && (
        <button
          type="button"
          className="ai-msg__review-btn"
          onClick={() => onMarkReviewed(!reviewed)}
        >
          {reviewed ? t('ai.markUnreviewed') : t('ai.markReviewed')}
        </button>
      )}
    </div>
  );
}
