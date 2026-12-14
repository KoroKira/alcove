import React, { useState } from 'react';
import { PenLine, FileText, Columns3, GanttChart, ArrowRight, Zap, BookOpen, CheckCircle2, Loader } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useOllamaModels } from '../hooks/useOllama';
import OllamaSetup from './OllamaSetup';
import { Button, Kbd } from './primitives';
import './Onboarding.scss';

interface Props {
  onDone: () => void;
  onCreatePad: (type: 'canvas' | 'document' | 'kanban' | 'gantt') => void;
  /** Seed the "Guide Alcove" pad. `open: true` selects it right away. */
  onSeedWelcome: (opts: { open: boolean }) => void;
}

// 4 steps: welcome → local-AI check (Alcove's own differentiator vs cloud
// tools like Recall — silently broken AI is a much worse first impression
// than a broken feature the user hasn't tried yet) → first pad → shortcuts.
const STEPS = 4;

export default function Onboarding({ onDone, onCreatePad, onSeedWelcome }: Props) {
  const { t } = useTranslation();
  const [step, setStep] = useState(0);
  const [picked, setPicked] = useState<string | null>(null);
  const ollama = useOllamaModels();

  const next = () => {
    if (step < STEPS - 1) setStep(s => s + 1);
    else finish({ open: false });
  };

  // Always seed the guide once (so it's discoverable later); only open it now
  // when the user explicitly asks to.
  const finish = ({ open }: { open: boolean }) => {
    onSeedWelcome({ open });
    localStorage.setItem('alcove_onboarded', '1');
    onDone();
  };

  const skip = () => { localStorage.setItem('alcove_onboarded', '1'); onDone(); };

  return (
    <div className="onboarding">
      {/* Progress dots */}
      <div className="onboarding__dots" role="img" aria-label={t('onboarding.stepLabel', { current: step + 1, total: STEPS })}>
        {Array.from({ length: STEPS }).map((_, i) => (
          <span key={i} className={`onboarding__dot${i === step ? ' onboarding__dot--active' : i < step ? ' onboarding__dot--done' : ''}`} />
        ))}
      </div>

      {/* Step 0: Welcome */}
      {step === 0 && (
        <div className="onboarding__step">
          <div className="onboarding__logo">
            <Zap size={48} />
          </div>
          <h1 className="onboarding__h1">{t('onboarding.welcomeTitle')}<br /><span className="onboarding__accent">Alcove</span></h1>
          <p className="onboarding__p">{t('onboarding.welcomeSubtitle')}</p>
          <Button variant="primary" size="lg" onClick={next}>
            {t('onboarding.start')} <ArrowRight size={16} />
          </Button>
          <Button variant="ghost" size="sm" className="onboarding__skip" onClick={skip}>{t('onboarding.skip')}</Button>
        </div>
      )}

      {/* Step 1: Local AI check — Alcove's AI runs 100% on your own machine
          via Ollama, unlike cloud tools. A new user who skips this and only
          discovers it's not configured deep inside some other feature gets a
          confusing silent failure instead of a clear "here's what to do". */}
      {step === 1 && (
        <div className="onboarding__step onboarding__step--wide">
          {ollama.available === null && (
            <>
              <div className="onboarding__logo">
                <Loader size={40} className="onboarding__spin" />
              </div>
              <h2 className="onboarding__h2">{t('onboarding.checkingAi')}</h2>
              <p className="onboarding__p">{t('onboarding.checkingAiSubtitle')}</p>
            </>
          )}
          {ollama.available === true && (
            <>
              <div className="onboarding__logo onboarding__logo--done">
                <CheckCircle2 size={40} />
              </div>
              <h2 className="onboarding__h2">{t('onboarding.aiDetected')}</h2>
              <p className="onboarding__p">
                {t('onboarding.aiModels', { count: ollama.modelNames.length })}
                {ollama.modelNames.length > 0 && <> (<strong>{ollama.modelNames.slice(0, 3).join(', ')}</strong>{ollama.modelNames.length > 3 ? '…' : ''})</>}.{' '}
                {t('onboarding.aiReady')}
              </p>
              <Button variant="primary" size="lg" onClick={next}>
                {t('onboarding.continue')} <ArrowRight size={16} />
              </Button>
            </>
          )}
          {ollama.available === false && (
            <>
              <OllamaSetup onDone={next} />
              <Button variant="ghost" size="sm" className="onboarding__skip" onClick={next}>{t('onboarding.configureLater')}</Button>
            </>
          )}
        </div>
      )}

      {/* Step 2: Create first pad */}
      {step === 2 && (
        <div className="onboarding__step">
          <h2 className="onboarding__h2">{t('onboarding.createFirstPad')}</h2>
          <p className="onboarding__p">{t('onboarding.createFirstPadSubtitle')}</p>
          <div className="onboarding__pad-grid">
            {[
              { type: 'canvas' as const, icon: <PenLine size={24} />, label: t('onboarding.canvasLabel'), desc: t('onboarding.canvasDesc'), color: 'var(--ap-accent)' },
              { type: 'document' as const, icon: <FileText size={24} />, label: t('onboarding.documentLabel'), desc: t('onboarding.documentDesc'), color: 'var(--ap-accent2)' },
              { type: 'kanban' as const, icon: <Columns3 size={24} />, label: t('onboarding.kanbanLabel'), desc: t('onboarding.kanbanDesc'), color: 'var(--ap-green)' },
              { type: 'gantt' as const, icon: <GanttChart size={24} />, label: t('onboarding.ganttLabel'), desc: t('onboarding.ganttDesc'), color: 'var(--ap-orange)' },
            ].map(({ type, icon, label, desc, color }) => (
              <button
                key={type}
                className={`onboarding__pad-card${picked === type ? ' onboarding__pad-card--active' : ''}`}
                style={{ '--card-color': color } as React.CSSProperties}
                onClick={() => { setPicked(type); onCreatePad(type); next(); }}
              >
                <span className="onboarding__pad-icon">{icon}</span>
                <span className="onboarding__pad-label">{label}</span>
                <span className="onboarding__pad-desc">{desc}</span>
              </button>
            ))}
          </div>
          <Button variant="ghost" size="sm" className="onboarding__skip" onClick={next}>{t('onboarding.decideLater')}</Button>
        </div>
      )}

      {/* Step 3: Ready */}
      {step === 3 && (
        <div className="onboarding__step">
          <div className="onboarding__logo onboarding__logo--done">✓</div>
          <h2 className="onboarding__h2">{t('onboarding.readyTitle')}</h2>
          <p className="onboarding__p">{t('onboarding.readySubtitle')}</p>
          <div className="onboarding__tips">
            {[
              { kbd: '⌘K', desc: t('onboarding.tipSearch') },
              { kbd: '⌘N', desc: t('onboarding.tipNewPad') },
              { kbd: '⌘⇧N', desc: t('onboarding.tipQuickCapture') },
              { kbd: '⌘/', desc: t('onboarding.tipShortcuts') },
            ].map(({ kbd, desc }) => (
              <div key={kbd} className="onboarding__tip">
                <Kbd>{kbd}</Kbd>
                <span>{desc}</span>
              </div>
            ))}
          </div>
          <Button variant="primary" size="lg" onClick={() => finish({ open: true })}>
            <BookOpen size={16} /> {t('onboarding.openGuide')}
          </Button>
          <Button variant="ghost" size="sm" className="onboarding__skip" onClick={() => finish({ open: false })}>
            {t('onboarding.exploreMyself')}
          </Button>
        </div>
      )}
    </div>
  );
}

export function shouldShowOnboarding(): boolean {
  return !localStorage.getItem('alcove_onboarded');
}
