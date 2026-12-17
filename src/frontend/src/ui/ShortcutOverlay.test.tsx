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
    // Only the editor tab-focus entry (Ctrl+M / Ctrl+Shift+M on macOS)
    // keeps a literal Ctrl; every ⌘ entry stays ⌘.
    expect(keys.filter(k => k === 'Ctrl')).toHaveLength(1);
  });

  it('renders every registry shortcut', () => {
    render(<ShortcutOverlay onClose={vi.fn()} />);
    for (const s of SHORTCUTS) {
      expect(screen.getByText(s.descKey)).toBeInTheDocument();
    }
  });

  it('traps Tab inside the panel and restores focus on close', () => {
    const onClose = vi.fn();
    const view = render(<button type="button">Opener</button>);
    const opener = screen.getByRole('button', { name: 'Opener' });
    opener.focus();
    view.rerender(
      <>
        <button type="button">Opener</button>
        <ShortcutOverlay onClose={onClose} />
      </>,
    );
    const panel = screen.getByRole('dialog');
    const close = screen.getByRole('button', { name: 'shortcuts.close' });
    const search = screen.getByLabelText('shortcuts.searchPlaceholder');
    // Shift+Tab from the first focusable wraps to the last, never out.
    close.focus();
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(search);
    // Tab from the last wraps back to the first.
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(document.activeElement).toBe(close);
    expect(panel.contains(document.activeElement)).toBe(true);
    view.rerender(<button type="button">Opener</button>);
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Opener' }));
  });

  it('Escape closes without falling through to listeners behind it', () => {
    const onClose = vi.fn();
    const behind = vi.fn();
    document.addEventListener('keydown', behind);
    try {
      render(<ShortcutOverlay onClose={onClose} />);
      fireEvent.keyDown(document.body, { key: 'Escape' });
      expect(onClose).toHaveBeenCalledOnce();
      expect(behind).not.toHaveBeenCalled();
    } finally {
      document.removeEventListener('keydown', behind);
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
