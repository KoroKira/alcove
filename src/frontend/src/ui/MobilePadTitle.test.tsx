import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import MobilePadTitle from './MobilePadTitle';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'fr' } }),
  Trans: ({ children }: { children?: unknown }) => children,
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

describe('MobilePadTitle (issue #117)', () => {
  it('names the open pad with its type and opens the file drawer on tap', async () => {
    const onOpenFiles = vi.fn();
    render(<MobilePadTitle title="Réunion projet — compte rendu" padType="document" onOpenFiles={onOpenFiles} />);
    const bar = screen.getByRole('button', { name: /Réunion projet — compte rendu/ });
    expect(screen.getByText('Réunion projet — compte rendu')).toBeInTheDocument();
    expect(screen.getByText('dashboard.typeDocument')).toBeInTheDocument();
    await userEvent.setup().click(bar);
    expect(onOpenFiles).toHaveBeenCalledTimes(1);
  });

  it('omits the type label for an unknown pad type', () => {
    render(<MobilePadTitle title="Pad" padType="mystery" onOpenFiles={vi.fn()} />);
    expect(screen.getByText('Pad')).toBeInTheDocument();
    expect(screen.queryByText(/dashboard\.type/)).not.toBeInTheDocument();
  });
});
