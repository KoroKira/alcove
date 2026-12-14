import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import ShortcutOverlay from './ShortcutOverlay';
import { SHORTCUTS } from '../constants/shortcuts';

describe('ShortcutOverlay', () => {
  it('renders every registry shortcut', () => {
    render(<ShortcutOverlay onClose={vi.fn()} />);
    for (const s of SHORTCUTS) {
      expect(screen.getByText(s.descKey)).toBeInTheDocument();
    }
  });

  it('filters by search query', () => {
    render(<ShortcutOverlay onClose={vi.fn()} />);
    fireEvent.change(screen.getByLabelText('shortcuts.searchPlaceholder'), {
      target: { value: 'shortcuts.graph' },
    });
    expect(screen.getByText('shortcuts.graph')).toBeInTheDocument();
    expect(screen.queryByText('shortcuts.dashboard')).not.toBeInTheDocument();
  });
});
