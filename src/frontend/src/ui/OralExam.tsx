import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ApiError } from '../api/client';
import type { Rating } from '../lib/fsrs';
import { localDictation } from '../lib/localDictation';
import { fetchOralQueue, gradeCard, type ReviewCard } from '../lib/reviewApi';
import { speak, stopTTS } from '../lib/tts';

type Props = { onExit(): void; onSource(id: string): void };
const MAX_RESPONSE = 2000;

export default function OralExam({ onExit, onSource }: Props) {
  const { t } = useTranslation();
  const [cards, setCards] = useState<ReviewCard[]>();
  const [failed, setFailed] = useState(false);
  const [grades, setGrades] = useState<Rating[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    fetchOralQueue(controller.signal).then(data => {
      if (!controller.signal.aborted) setCards(data.cards.slice(0, 20));
    }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, []);
  const card = cards?.[grades.length];
  return <section className="oral-exam">
    <h2>{t('oral507.start')}</h2>
    {!cards ? <p role="status">{t(failed ? 'oral507.failed' : 'oral507.loading')}</p>
      : !cards.length ? <p>{t('oral507.empty')}</p>
      : card ? <>
        <p aria-live="polite">{grades.length + 1} / {cards.length}</p>
        <Question key={card.id} card={card} onSource={onSource}
          next={rating => setGrades([...grades, rating])} />
      </> : <p role="status">{t('oral507.summary', {
        total: grades.length, again: grades.filter(g => g === 1).length,
      })}</p>}
    <button onClick={onExit}>{t(card ? 'oral507.quit' : 'oral507.back')}</button>
  </section>;
}

function Question({ card, onSource, next }: Pick<Props, 'onSource'> & {
  card: ReviewCard; next(rating: Rating): void;
}) {
  const { t, i18n } = useTranslation();
  const lang = new Intl.Locale(i18n.language).maximize();
  const locale = `${lang.language}-${lang.region}`;
  const options = card.format === 'qcm' && card.format_data && 'options' in card.format_data
    && Array.isArray(card.format_data.options)
    ? card.format_data.options.filter(x => typeof x === 'string').join('. ') : '';
  const prompt = card.question.replaceAll('____', t('oral507.blank')) + (options ? '. ' + options : '');
  const [answer, setAnswer] = useState('');
  const [phase, setPhase] = useState<'answer' | 'correct' | 'saving' | 'saved' | 'stale'>('answer');
  const [voiceError, setVoiceError] = useState(false);
  const [micError, setMicError] = useState(false);
  const [listening, setListening] = useState(false);
  const [saveError, setSaveError] = useState(false);
  const [mic, setMic] = useState<Awaited<ReturnType<typeof localDictation>>>(null);
  const recording = useRef(false);
  const grade = useRef<Rating | null>(null);
  function listen() {
    setVoiceError(!speak(prompt, locale, { error: () => setVoiceError(true) }));
  }
  useEffect(() => {
    let closed = false;
    let active: typeof mic = null;
    listen();
    setMic(null);
    setListening(false);
    void localDictation(locale).then(device => {
      if (!device || closed) return;
      active = device;
      device.onresult = event => {
        if (closed || !recording.current) return;
        const text = event.results[0]?.[0]?.transcript;
        if (text) setAnswer(old => [old, text].join(' ').trim().slice(0, MAX_RESPONSE));
        else setMicError(true);
      };
      device.onerror = () => {
        if (closed || !recording.current) return;
        recording.current = false;
        setMicError(true);
        setListening(false);
      };
      device.onend = () => {
        if (closed) return;
        recording.current = false;
        setListening(false);
      };
      setMic(device);
    });
    return () => { closed = true; stopTTS(); active?.abort(); };
    // A keyed question owns its voice and microphone until unmount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [locale, prompt]);

  function dictate() {
    stopTTS();
    try {
      if (!mic?.processLocally) throw new Error();
      setMicError(false);
      setListening(true);
      recording.current = true;
      mic.start();
    } catch {
      recording.current = false;
      setListening(false);
      setMicError(true);
    }
  }

  function cancelDictation() {
    recording.current = false;
    setListening(false);
    mic?.abort();
  }

  async function validate(rating: Rating) {
    if (phase !== 'correct' || grade.current !== null) return;
    grade.current = rating;
    setPhase('saving');
    setSaveError(false);
    try {
      await gradeCard(card.id, rating, card.reps);
      setPhase('saved');
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) return setPhase('stale');
      grade.current = null;
      setSaveError(true);
      setPhase('correct');
    }
  }

  return <>
    <h3>{card.question}</h3>
    {options && <p>{options}</p>}
    <button disabled={listening} onClick={listen}>{t('oral507.replay')}</button>
    {voiceError && <p role="status">{t('oral507.noVoice')}</p>}
    <label>{t('oral507.write')}
      <textarea rows={4} maxLength={MAX_RESPONSE} value={answer} readOnly={phase !== 'answer'}
        onChange={e => setAnswer(e.target.value.slice(0, MAX_RESPONSE))} />
    </label>
    {phase === 'answer' ? <>
      {mic ? <button onClick={listening ? cancelDictation : dictate}>
        {t(listening ? 'oral507.stop' : 'oral507.dictate')}
      </button> : <p>{t('oral507.noMic')}</p>}
      {micError && <p role="alert">{t('oral507.micError')}</p>}
      <button className="oral-start" disabled={listening || !answer.trim()}
        onClick={() => { stopTTS(); setPhase('correct'); }}>{t('oral507.correct')}</button>
    </> : <>
      <h3>{t('oral507.expected')}</h3>
      <p>{card.answer}</p>
      <blockquote>{card.source_excerpt}</blockquote>
      <button onClick={() => onSource(card.pad_id!)}>{t('oral507.source')} · {card.pad_title}</button>
      {phase === 'saved' ? <button className="oral-start" onClick={() => next(grade.current!)}>
        {t('oral507.next')}</button>
        : phase === 'stale' ? <p role="alert">{t('oral507.stale')}</p> : <>
          <p>{t('oral507.validate')}</p>
          {(['Again', 'Hard', 'Good', 'Easy'] as const).map((key, index) =>
            <button key={key} disabled={phase === 'saving'} onClick={() => validate((index + 1) as Rating)}>
              {t(`flashcardStudio.rating${key}`)}
            </button>)}
          {saveError && <p role="alert">{t('flashcardStudio.gradeSaveFailed')}</p>}
        </>}
    </>}
  </>;
}
