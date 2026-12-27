/**
 * Linked-context panel (lot D, honest "augmented browsing"): from a source
 * pad, the semantically closest pads in the workspace, visible at the top
 * of the pad instead of buried under it. Reuses the same embeddings /
 * related-pads ranking as MCP similar_pads — no fabricated relevance: the
 * cosine score is shown, neighbours below the threshold are not invented,
 * and the not-indexed / no-neighbour states say so plainly.
 */
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link2, ChevronDown, ChevronRight } from 'lucide-react';
import type { RelatedPad } from '../hooks/useRelatedPads';
import { useIsPhone } from '../hooks/useIsPhone';
import './RelatedPadsPanel.scss';

interface Props {
  related: RelatedPad[] | null;
  notIndexed: boolean;
  onSelectPad?: ((id: string) => void) | undefined;
}

export default function RelatedPadsPanel({ related, notIndexed, onSelectPad }: Props) {
  const { t } = useTranslation();
  // Open on desktop; on a phone (<= 768px) the five neighbours or the
  // indexing hint took the top of the screen above the document (mobile
  // audit 2026-12-27), so it starts folded to its header there. Follows
  // the breakpoint until the user toggles it.
  const isPhone = useIsPhone();
  const [userOpen, setUserOpen] = useState<boolean | null>(null);
  const open = userOpen ?? !isPhone;
  const bodyId = useId();

  if (related === null) return null; // loading: stay silent, no layout jump tease

  return (
    <section className="related-panel" aria-label={t('documentPad.linkedContext')}>
      <button
        className="related-panel__header"
        onClick={() => setUserOpen(!open)}
        aria-expanded={open}
        aria-controls={bodyId}
      >
        <Link2 size={13} />
        <span>{t('documentPad.linkedContext')}</span>
        {related.length > 0 && (
          <span className="related-panel__count">{related.length}</span>
        )}
        {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
      </button>
      {open && (
        related.length > 0 ? (
          <ul id={bodyId} className="related-panel__list">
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
          <p id={bodyId} className="related-panel__empty">
            {notIndexed ? t('documentPad.relatedHint') : t('documentPad.relatedNone')}
          </p>
        )
      )}
    </section>
  );
}
