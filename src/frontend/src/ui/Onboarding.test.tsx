import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import Onboarding from './Onboarding';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) =>
      opts ? `${key}:${Object.values(opts).join('/')}` : key,
    i18n: { language: 'fr' },
  }),
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

vi.mock('../hooks/useOllama', () => ({
  useOllamaModels: () => ({
    available: true,
    starting: false,
    models: [],
    modelNames: ['llama3.2'],
    chatModelNames: ['llama3.2'],
    defaultModel: 'llama3.2',
    refresh: vi.fn(),
  }),
}));

describe('Onboarding anti-slop', () => {
  it('opens on the Alcove arch mark, not a decorative icon box', () => {
    const { container } = render(
      <Onboarding onDone={vi.fn()} onCreatePad={vi.fn()} onSeedWelcome={vi.fn()} />,
    );
    const arch = container.querySelector('.onboarding__arch svg.alcove-arch');
    expect(arch).toBeInTheDocument();
    expect(arch?.querySelector('path')?.getAttribute('fill')).toBe('#534AB7');
    expect(container.querySelector('.onboarding__logo')).toBeNull();
  });

  it('walks welcome -> local AI -> first pad with matte single-accent cards', async () => {
    const user = userEvent.setup();
    const onCreatePad = vi.fn();
    const { container } = render(
      <Onboarding onDone={vi.fn()} onCreatePad={onCreatePad} onSeedWelcome={vi.fn()} />,
    );
    await user.click(screen.getByRole('button', { name: /onboarding\.start/ }));
    expect(screen.getByText('onboarding.aiDetected')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /onboarding\.continue/ }));
    const cards = container.querySelectorAll('.onboarding__pad-card');
    expect(cards).toHaveLength(4);
    // No per-type rainbow plumbing left on the cards.
    cards.forEach(card => expect(card.getAttribute('style')).toBeNull());
    await user.click(screen.getByRole('button', { name: /onboarding\.kanbanLabel/ }));
    expect(onCreatePad).toHaveBeenCalledWith('kanban');
  });
});

// Screen-reader journey (issue #33): onboarding is a modal dialog, and
// changing step must move focus to the new heading instead of dropping
// it on <body> when the clicked button unmounts.
describe('Onboarding accessibility', () => {
  it('is a labelled modal dialog with a heading', () => {
    render(<Onboarding onDone={vi.fn()} onCreatePad={vi.fn()} onSeedWelcome={vi.fn()} />);
    expect(screen.getByRole('dialog')).toHaveAttribute('aria-modal', 'true');
    expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument();
  });

  it('moves focus to the next step heading', async () => {
    const user = userEvent.setup();
    render(<Onboarding onDone={vi.fn()} onCreatePad={vi.fn()} onSeedWelcome={vi.fn()} />);
    await user.click(screen.getByRole('button', { name: /onboarding\.start/ }));
    const heading = screen.getByRole('heading', { level: 2 });
    expect(heading).toHaveFocus();
  });
});
