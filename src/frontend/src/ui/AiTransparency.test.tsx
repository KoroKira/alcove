import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AiInteractionNotice, AiProvenanceLine } from './AiTransparency';
import {
  aiProvenanceMarkdown, newAiProvenance, serializeMessageForPersistence,
  type Message,
} from '../lib/chatTypes';

describe('AiInteractionNotice (#255)', () => {
  it('states the user talks to an AI, with the model when known', () => {
    render(<AiInteractionNotice model="llama3.2" />);
    // Global test mock renders i18n keys + interpolation values.
    expect(screen.getByRole('note')).toHaveTextContent('ai.transparencyNotice');
    expect(screen.getByRole('note')).toHaveTextContent('llama3.2');
  });

  it('stays honest without a model name', () => {
    render(<AiInteractionNotice />);
    expect(screen.getByRole('note')).toHaveTextContent('ai.transparencyNoticeNoModel');
  });
});

describe('AiProvenanceLine (#255)', () => {
  const full: Message = {
    role: 'assistant',
    content: 'Réponse [[1]].',
    sources: [{ n: 1, pad_id: 'p1', pad_name: 'Note A', score: 0.9 }],
    provenance: {
      model: 'llama3.2', provider: 'Ollama',
      generatedAt: '2026-12-18T01:40:00.000Z',
      generationId: '12345678-aaaa-bbbb-cccc-dddddddddddd',
    },
  };

  it('marks the answer with model, provider, date, sources and short id', () => {
    const { container } = render(<AiProvenanceLine msg={full} />);
    const line = container.querySelector('.ai-msg__provenance')!;
    expect(line).toHaveTextContent('llama3.2 (Ollama)');
    expect(line).toHaveTextContent('12345678');
    expect(line.getAttribute('title')).toContain('12345678-aaaa');
  });

  it('says details are not recorded for pre-provenance answers, inventing nothing', () => {
    const { container } = render(<AiProvenanceLine msg={{ role: 'assistant', content: 'Ancienne réponse.' }} />);
    const line = container.querySelector('.ai-msg__provenance')!;
    expect(line).not.toHaveTextContent('Ollama');
    expect(line).toHaveTextContent('ai.provenanceDetailsUnknown');
  });

  it('renders nothing for user or empty messages', () => {
    const { container, rerender } = render(<AiProvenanceLine msg={{ role: 'user', content: 'q' }} />);
    expect(container.querySelector('.ai-msg__provenance')).not.toBeInTheDocument();
    rerender(<AiProvenanceLine msg={{ role: 'assistant', content: '  ' }} />);
    expect(container.querySelector('.ai-msg__provenance')).not.toBeInTheDocument();
  });
});

describe('provenance helpers (#255)', () => {
  it('stamps model, provider, timestamp and a generation id', () => {
    const prov = newAiProvenance('qwen3:8b');
    expect(prov.model).toBe('qwen3:8b');
    expect(prov.provider).toBe('Ollama');
    expect(prov.generationId).toBeTruthy();
    expect(Number.isNaN(new Date(prov.generatedAt ?? '').getTime())).toBe(false);
  });

  it('persists provenance and source references without excerpts', () => {
    const wire = serializeMessageForPersistence({
      role: 'assistant', content: 'R [[1]]',
      provenance: { model: 'm', provider: 'Ollama', generationId: 'g1' },
      sources: [{ n: 1, pad_id: 'p1', pad_name: 'Note A', score: 0.9, chunk_text: 'secret excerpt' }],
    });
    expect(wire.provenance?.generationId).toBe('g1');
    expect(wire.sources).toEqual([{ n: 1, pad_id: 'p1', pad_name: 'Note A', score: 0.9 }]);
    expect(JSON.stringify(wire)).not.toContain('secret excerpt');
  });

  it('keeps user messages in the old wire shape', () => {
    expect(serializeMessageForPersistence({ role: 'user', content: 'q' }))
      .toEqual({ role: 'user', content: 'q' });
  });

  it('markdown block carries the marking into a saved pad', () => {
    const md = aiProvenanceMarkdown({
      role: 'assistant', content: 'R',
      provenance: { model: 'm', provider: 'Ollama', generationId: 'g1' },
    });
    expect(md).toContain('m (Ollama)');
    expect(md).toContain('g1');
  });
});
