import { useEffect, useReducer, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowDown, ArrowUp, SkipBack, SkipForward, X } from 'lucide-react';
import { LIMIT, ListenQueue, RATES } from '../lib/listenQueue';
import { getTTSState } from '../lib/tts';
import './ListenButton.scss';

export default function ListenQueueDialog({ user }: { user: string }) {
  const { t, i18n } = useTranslation();
  const [, redraw] = useReducer(n => n + 1, 0);
  const [queue] = useState(() => new ListenQueue(user, redraw));
  const [pad, setPad] = useState('');
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => queue.connect(), [queue]);
  useEffect(() => {
    const open = (event: Event) => {
      const id = (event as CustomEvent<string>).detail;
      setPad(id);
      void queue.open(id);
      dialog.current?.showModal();
    };
    window.addEventListener('alcove:listen', open);
    return () => window.removeEventListener('alcove:listen', open);
  }, [queue]);

  const { items, current, offset, rate } = queue.cursor;
  const index = items.indexOf(current);
  const lang = i18n.language;
  const playing = queue.active && getTTSState() === 'playing';
  const visible = items.filter(item => queue.available(item));
  return (
    <>
    {(queue.active || queue.loading) && (
      <button className="listen-reopen" onClick={() => {
        void queue.open(pad);
        dialog.current?.showModal();
      }}>{t('listenQueue.title')} · {index + 1}/{items.length}</button>
    )}
    <dialog ref={dialog} className="listen-queue" aria-label={t('listenQueue.title')}>
      <header>
        <strong>{t('listenQueue.title')} · {visible.length}/{LIMIT}</strong>
        <button aria-label={t('common.close')} onClick={() => dialog.current?.close()}><X size={18} /></button>
      </header>
      <section>
        {(['document', 'summary'] as const).map(source => {
          const key = pad + ':' + source;
          return queue.available(key) && (
            <button key={key} disabled={items.includes(key)} onClick={() => queue.add(pad, source)}>
              + {t('listenQueue.' + source)}
            </button>
          );
        })}
      </section>
      {queue.message && <p role="status">{t('listenQueue.' + queue.message)}</p>}
      {!items.length && <p>{t('listenQueue.empty')}</p>}
      {!!visible.length && <>
        <section>
          <button disabled={index <= 0} aria-label={t('listenQueue.previous')} onClick={() => queue.play(items[index - 1]!, lang)}><SkipBack size={16} /></button>
          <button className="primary" disabled={queue.loading} onClick={() => queue.toggle(lang)}>
            {t(playing ? 'ai.listenPause' : 'ai.listen')}
          </button>
          <button disabled={!items[index + 1]} aria-label={t('listenQueue.next')} onClick={() => queue.play(items[index + 1]!, lang)}><SkipForward size={16} /></button>
          <button disabled={!queue.active && !queue.loading} onClick={() => queue.stop()}>{t('ai.listenStop')}</button>
          <select aria-label={t('ai.listenRate')} value={rate} onChange={e => queue.speed(Number(e.target.value))}>
            {RATES.map(r => <option key={r} value={r}>{r}×</option>)}
          </select>
        </section>
        <ol>
          {visible.map((item, i) => (
            <li key={item} aria-current={current === item}>
              <button onClick={() => queue.play(item, lang)}>
                {i + 1}. {queue.title(item)}
                {item.endsWith(':summary') && ' · ' + t('listenQueue.summary')}
                {item === current && queue.active && <small> · {offset + 1}/{queue.total}</small>}
              </button>
              <button disabled={!i} aria-label={t('listenQueue.up')} onClick={() => queue.move(i, -1)}><ArrowUp size={16} /></button>
              <button disabled={i === items.length - 1} aria-label={t('listenQueue.down')} onClick={() => queue.move(i, 1)}><ArrowDown size={16} /></button>
              <button aria-label={t('listenQueue.remove')} onClick={() => queue.remove(item)}><X size={16} /></button>
            </li>
          ))}
        </ol>
      </>}
    </dialog>
    </>
  );
}
