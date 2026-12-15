import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import ShortcutOverlay from './ShortcutOverlay';
import { SHORTCUTS } from '../constants/shortcuts';

const setPlatform = (platform: string) =>
  Object.defineProperty(navigator, 'platform', { value: platform, configurable: true });

describe('ShortcutOverlay', () => {
  afterEach(() => setPlatform(''));

  it('shows Ctrl instead of ⌘ on Windows/Linux', () => {
    setPlatform('Win32');
    const { container } = render(<ShortcutOverlay onClose={vi.fn()} />);
    const keys = [...container.querySelectorAll('.shortcut__key')].map(k => k.textContent);
    expect(keys).toContain('Ctrl');
    expect(keys).not.toContain('⌘');
    expect(screen.getByText('shortcuts.kanbanSaveClose')).toBeInTheDocument();
  });

  it('keeps ⌘ on macOS', () => {
    setPlatform('MacIntel');
    const { container } = render(<ShortcutOverlay onClose={vi.fn()} />);
    const keys = [...container.querySelectorAll('.shortcut__key')].map(k => k.textContent);
    expect(keys).toContain('⌘');
    expect(keys).not.toContain('Ctrl');
  });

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
