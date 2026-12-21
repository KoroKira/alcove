/**
 * Per-note quiz session (chantier #19, Recall's "Test Your Knowledge"
 * per-card tab). Linear flow: show question → reveal answer → self-mark
 * correct/incorrect → next. Score shown at the end, where kept questions
 * (errors pre-checked) can be sent to the persisted FSRS queue (#120):
 * a wrong answer resurfaces tomorrow, a kept correct one is scheduled
 * as Good. Discarding everything keeps the quiz a pure self-check.
 */
import React, { useEffect, useRef, useState } from 'react';
import { useModalKeyboard } from '../hooks/useModalKeyboard';
import { useTranslation } from 'react-i18next';
import { X, Eye, Check, RotateCcw } from 'lucide-react';
import type { QuizQuestion } from '../lib/aiPrompts';
import { saveQuizResults } from '../lib/reviewApi';
import type { AiProvenance } from '../lib/chatTypes';
import { AiOutputMark } from './AiTransparency';
import './QuizModal.scss';

interface Props {
  questions: QuizQuestion[];
  onClose: () => void;
  /** Source pad provenance for cards sent to the review queue. */
  padId?: string | null;
  padTitle?: string | null;
  /** Generation provenance (#255): marked in the modal and persisted
   *  with the cards sent to the review queue. */
  provenance?: AiProvenance | undefined;
}

export default function QuizModal({ questions, onClose, padId, padTitle, provenance }: Props) {
  const { t } = useTranslation();
  const [index, setIndex] = useState(0);
  const [revealed, setRevealed] = useState(false);
  const [results, setResults] = useState<boolean[]>([]);
  // Keep/discard for the FSRS queue; errors get pre-checked when the
  // quiz ends (see the effect below), correct answers start unchecked.
  const [kept, setKept] = useState<Set<number>>(new Set());
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');

  const total = questions.length;
  const done = index >= total;
  const current = !done ? questions[index] : null;
  const correctCount = results.filter(Boolean).length;

  const mark = (correct: boolean) => {
    setResults(prev => [...prev, correct]);
    setRevealed(false);
    setIndex(i => i + 1);
  };

  // Contrat modal partagé : Échap ferme cette surface seule (pas la
  // vue derrière), Tab piégé, focus restauré à l'ouvreur.
  const panelRef = useRef<HTMLDivElement>(null);
  useModalKeyboard(panelRef, onClose);

  const restart = () => {
    setIndex(0); setRevealed(false); setResults([]);
    setKept(new Set()); setSaveState('idle');
  };

  const totalQuestions = questions.length;
  useEffect(() => {
    if (index >= totalQuestions && totalQuestions > 0 && saveState === 'idle') {
      setKept(new Set(results.map((ok, i) => (ok ? -1 : i)).filter(i => i >= 0)));
    }
    // Only seed the checkboxes once, when the last answer lands.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [index, totalQuestions]);

  const toggleKept = (i: number) => setKept(prev => {
    const next = new Set(prev);
    next.has(i) ? next.delete(i) : next.add(i);
    return next;
  });

  const addToQueue = async () => {
    if (!kept.size || saveState === 'saving') return;
    setSaveState('saving');
    try {
      await saveQuizResults(
        [...kept].sort((a, b) => a - b).map(i => ({
          question: questions[i]!.q,
          answer: questions[i]!.a,
          correct: results[i] ?? false,
        })),
        padId,
        padTitle,
        provenance ? {
          ...(provenance.model ? { model: provenance.model } : {}),
          ...(provenance.generatedAt ? { generated_at: provenance.generatedAt } : {}),
          ...(provenance.generationId ? { generation_id: provenance.generationId } : {}),
        } : undefined,
      );
      setSaveState('saved');
    } catch {
      setSaveState('error');
    }
  };

  return (
    <div className="quiz-modal-overlay" onClick={onClose}>
      <div className="quiz-modal" ref={panelRef} role="dialog" aria-modal="true" aria-label={t('ai.quizTitle', { defaultValue: 'Test de compréhension' })} onClick={e => e.stopPropagation()}>
        <div className="quiz-modal__header">
          <div className="quiz-modal__title">
            {t('ai.quizTitle')}
          </div>
          <button className="quiz-modal__close" onClick={onClose} aria-label={t('common.close')}><X size={16} /></button>
        </div>
        <AiOutputMark provenance={provenance} />

        {total === 0 ? (
          <div className="quiz-modal__empty">
            {t('ai.quizEmpty')}
          </div>
        ) : done ? (
          <div className="quiz-modal__result">
            <div className="quiz-modal__score">{correctCount} / {total}</div>
            <div className="quiz-modal__score-label">
              {t('ai.quizScoreLabel')}
            </div>
            {saveState === 'saved' ? (
              <p className="quiz-modal__saved">{t('ai.quizSavedToQueue')}</p>
            ) : (
              <>
                <p className="quiz-modal__keep-label">{t('ai.quizKeepLabel')}</p>
                <ul className="quiz-modal__keep-list">
                  {questions.map((question, i) => (
                    <li key={i} className={results[i] ? '' : 'quiz-modal__keep-item--wrong'}>
                      <label>
                        <input
                          type="checkbox"
                          checked={kept.has(i)}
                          onChange={() => toggleKept(i)}
                          aria-label={question.q}
                        />
                        <span>{question.q}</span>
                      </label>
                    </li>
                  ))}
                </ul>
                {saveState === 'error' && (
                  <p className="quiz-modal__save-error">{t('ai.quizSaveFailed')}</p>
                )}
                <button
                  className="quiz-modal__add-queue"
                  onClick={addToQueue}
                  disabled={!kept.size || saveState === 'saving'}
                >
                  {saveState === 'saving'
                    ? t('ai.quizSaving')
                    : t('ai.quizAddToQueue', { count: kept.size })}
                </button>
              </>
            )}
            <button className="quiz-modal__restart" onClick={restart}>
              <RotateCcw size={13} /> {t('ai.quizRestart')}
            </button>
          </div>
        ) : (
          <>
            <div className="quiz-modal__progress">{index + 1} / {total}</div>
            <div className="quiz-modal__question">{current!.q}</div>
            {revealed ? (
              <>
                <div className="quiz-modal__answer">{current!.a}</div>
                <div className="quiz-modal__mark-actions">
                  <button className="quiz-modal__mark quiz-modal__mark--wrong" onClick={() => mark(false)}>
                    {t('ai.quizReview')}
                  </button>
                  <button className="quiz-modal__mark quiz-modal__mark--right" onClick={() => mark(true)}>
                    <Check size={13} /> {t('ai.quizCorrect')}
                  </button>
                </div>
              </>
            ) : (
              <button className="quiz-modal__reveal" onClick={() => setRevealed(true)}>
                <Eye size={13} /> {t('ai.quizReveal')}
              </button>
            )}
          </>
        )}
      </div>
    </div>
  );
}
