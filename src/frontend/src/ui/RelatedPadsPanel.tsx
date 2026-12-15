/**
 * Linked-context panel (lot D, honest "augmented browsing"): from a source
 * pad, the semantically closest pads in the workspace, visible at the top
 * of the pad instead of buried under it. Reuses the same embeddings /
 * related-pads ranking as MCP similar_pads — no fabricated relevance: the
 * cosine score is shown, neighbours below the threshold are not invented,
 * and the not-indexed / no-neighbour states say so plainly.
 */
import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Sparkles, ChevronDown, ChevronRight } from 'lucide-react';
import type { RelatedPad } from '../hooks/useRelatedPads';
import './RelatedPadsPanel.scss';

interface Props {
  related: RelatedPad[] | null;
  notIndexed: boolean;
  onSelectPad?: ((id: string) => void) | undefined;
}

export default function RelatedPadsPanel({ related, notIndexed, onSelectPad }: Props) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(true);

  if (related === null) return null; // loading: stay silent, no layout jump tease

  return (
    <section className="related-panel" aria-label={t('documentPad.linkedContext')}>
      <button
        className="related-panel__header"
        onClick={() => setOpen(o => !o)}
        aria-expanded={open}
      >
        <Sparkles size={13} />
        <span>{t('documentPad.linkedContext')}</span>
        {related.length > 0 && (
          <span className="related-panel__count">{related.length}</span>
        )}
        {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
      </button>
      {open && (
        related.length > 0 ? (
          <ul className="related-panel__list">
            {related.map(r => (
              <li key={r.pad_id}>
                <button
                  className="related-panel__item"
                  onClick={() => onSelectPad?.(r.pad_id)}
                  title={t('documentPad.similarity', { percent: Math.round(r.score * 100) })}
                >
                  <span className="related-panel__name">{r.pad_name}</span>
                  {(r.source_type || r.source_author) && (
                    <span className="related-panel__source">
                      {[r.source_type, r.source_author].filter(Boolean).join(' · ')}
                    </span>
                  )}
                  <span className="related-panel__bar" aria-hidden="true">
                    <span
                      className="related-panel__bar-fill"
                      style={{ width: `${Math.round(r.score * 100)}%` }}
                    />
                  </span>
                  <span className="related-panel__score">{Math.round(r.score * 100)}%</span>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="related-panel__empty">
            {notIndexed ? t('documentPad.relatedHint') : t('documentPad.relatedNone')}
          </p>
        )
      )}
    </section>
  );
}
