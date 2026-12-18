/**
 * Visible provenance (Recall gap, #121 data): where a pad came from,
 * who made it, how it was transformed, when it entered Alcove.
 * One sober line, shared by Dashboard cards (compact) and
 * DocumentPad (full, labelled). Unknown fields are omitted, never
 * invented; a pad with no provenance renders nothing.
 */
import React from 'react';
import { useTranslation } from 'react-i18next';
import './ProvenanceLine.scss';

export interface ProvenanceFields {
  sourceUrl?: string | undefined;
  sourceType?: string | undefined;
  sourceAuthor?: string | undefined;
  sourceTransform?: string | undefined;
  ingestedAt?: string | undefined;
  /** Creation channel (#255): "agent" pads are marked as agent-written. */
  createdVia?: string | undefined;
}

interface Props extends ProvenanceFields {
  variant?: 'compact' | 'full';
  className?: string;
}

export function sourceHost(sourceUrl?: string | undefined): string {
  if (!sourceUrl) return '';
  try {
    return new URL(sourceUrl).hostname.replace(/^www\./, '');
  } catch {
    return '';
  }
}

/** True when there is anything honest to show. */
export function hasProvenance(fields: ProvenanceFields): boolean {
  return Boolean(
    fields.sourceType || fields.sourceAuthor
    || fields.sourceTransform || fields.ingestedAt
    || fields.createdVia === 'agent',
  );
}

const ProvenanceLine: React.FC<Props> = ({
  sourceUrl, sourceType, sourceAuthor, sourceTransform, ingestedAt, createdVia,
  variant = 'compact', className = '',
}) => {
  const { t, i18n } = useTranslation();
  if (!hasProvenance({ sourceType, sourceAuthor, sourceTransform, ingestedAt, createdVia })) {
    return null;
  }
  const host = sourceHost(sourceUrl);
  // "web" says nothing the host doesn't; a named type (youtube, pdf,
  // obsidian…) is the informative part and replaces the host in
  // compact mode. Full mode keeps both: label + link.
  const typeLabel = sourceType
    ? t(`provenance.types.${sourceType}`, { defaultValue: sourceType })
    : '';
  const transformLabel = sourceTransform
    ? t(`provenance.transforms.${sourceTransform}`, { defaultValue: sourceTransform })
    : '';
  const dateLabel = ingestedAt
    ? new Date(ingestedAt).toLocaleDateString(i18n.language, {
        day: 'numeric', month: 'short', year: 'numeric',
      })
    : '';

  if (variant === 'full') {
    const source = host || typeLabel;
    return (
      <div className={`provenance-line provenance-line--full ${className}`}>
        {source && (
          <span>
            {t('provenance.source')}{' '}
            {sourceUrl && host ? (
              <a href={sourceUrl} target="_blank" rel="noreferrer">{host}</a>
            ) : source}
            {host && typeLabel && host !== typeLabel ? ` (${typeLabel})` : ''}
          </span>
        )}
        {sourceAuthor && <span>{t('provenance.author', { author: sourceAuthor })}</span>}
        {transformLabel && <span>{t('provenance.transform', { transform: transformLabel })}</span>}
        {createdVia === 'agent' && <span>{t('ai.agentCreatedPad')}</span>}
        {dateLabel && <span>{t('provenance.addedOn', { date: dateLabel })}</span>}
      </div>
    );
  }

  const primary = sourceType && sourceType !== 'web' ? typeLabel : host || typeLabel;
  const parts = [
    primary, sourceAuthor, transformLabel, dateLabel,
    createdVia === 'agent' ? t('ai.agentCreatedPad') : '',
  ].filter(Boolean);
  return (
    <div className={`provenance-line provenance-line--compact ${className}`} title={parts.join(' · ')}>
      {parts.join(' · ')}
    </div>
  );
};

export default ProvenanceLine;
