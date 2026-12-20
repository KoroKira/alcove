import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import MobileBottomNav from './MobileBottomNav';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'fr' } }),
  Trans: ({ children }: { children?: unknown }) => children,
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

function props(overrides: Partial<React.ComponentProps<typeof MobileBottomNav>> = {}) {
  return {
    active: 'home' as const,
    reviewBadge: 0,
    onHome: vi.fn(),
    onSearch: vi.fn(),
    onAdd: vi.fn(),
    onDraw: vi.fn(),
    onReview: vi.fn(),
    onFiles: vi.fn(),
    ...overrides,
  };
}

describe('MobileBottomNav (issue #117)', () => {
  it('renders the six thumb destinations and routes clicks', async () => {
    const p = props();
    render(<MobileBottomNav {...p} />);
    expect(screen.getByRole('navigation', { name: 'nav.main' })).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /nav\.home/ }));
    expect(p.onHome).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button', { name: /nav\.searchShort/ }));
    expect(p.onSearch).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button', { name: 'nav.add' }));
    expect(p.onAdd).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button', { name: 'create.blankDrawing' }));
    expect(p.onDraw).toHaveBeenCalledTimes(1);
    expect(screen.getByText('nav.drawShort')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /nav\.review/ }));
    expect(p.onReview).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button', { name: /sidebar\.files/ }));
    expect(p.onFiles).toHaveBeenCalledTimes(1);
  });

  it('disables the draw shortcut while a pad is being created', () => {
    render(<MobileBottomNav {...props({ drawDisabled: true })} />);
    expect(screen.getByRole('button', { name: 'create.blankDrawing' })).toBeDisabled();
  });

  it('marks the active destination and shows the review badge', () => {
    render(<MobileBottomNav {...props({ active: 'review', reviewBadge: 7 })} />);
    expect(screen.getByRole('button', { name: /nav\.review/ }))
      .toHaveAttribute('aria-current', 'page');
    expect(screen.getByText('7')).toBeInTheDocument();
  });
});
