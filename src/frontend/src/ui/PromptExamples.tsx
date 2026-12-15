import React from 'react';
import { CornerDownLeft } from 'lucide-react';
import './PromptExamples.scss';

/**
 * Concrete example prompts for an empty assistant. Clicking one fills the
 * input (it does not send): the examples contain [placeholders] the user
 * adjusts first. Matte rows, tool density — no decorative icon, no glow.
 */
export default function PromptExamples({
  label,
  examples,
  onPick,
}: {
  label: string;
  examples: string[];
  onPick: (example: string) => void;
}) {
  return (
    <div className="prompt-examples">
      <div className="prompt-examples__label">{label}</div>
      <ul className="prompt-examples__list">
        {examples.map(example => (
          <li key={example}>
            <button
              type="button"
              className="prompt-examples__item"
              onClick={() => onPick(example)}
            >
              <span className="prompt-examples__text">{example}</span>
              <CornerDownLeft size={12} className="prompt-examples__hint" aria-hidden="true" />
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
