import React, { useRef, useState } from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { useMenuKeyboard } from './useMenuKeyboard';

function Harness({ onClose }: { onClose: () => void }) {
  const [open, setOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  useMenuKeyboard(menuRef, open, () => { onClose(); setOpen(false); });
  return (
    <div>
      <button onClick={() => setOpen(true)}>opener</button>
      <button>after</button>
      {open && (
        <div ref={menuRef} role="menu">
          <button role="menuitem">first</button>
          <button role="menuitem" disabled>disabled</button>
          <button role="menuitem">last</button>
        </div>
      )}
    </div>
  );
}

const openMenu = () => {
  const opener = screen.getByRole('button', { name: 'opener' });
  opener.focus();
  fireEvent.click(opener);
  return opener;
};

describe('useMenuKeyboard', () => {
  it('focuses the first item on open and walks with arrows/Home/End, skipping disabled', () => {
    render(<Harness onClose={vi.fn()} />);
    openMenu();
    expect(screen.getByRole('menuitem', { name: 'first' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitem', { name: 'last' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitem', { name: 'first' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'End' });
    expect(screen.getByRole('menuitem', { name: 'last' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'Home' });
    expect(screen.getByRole('menuitem', { name: 'first' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowUp' });
    expect(screen.getByRole('menuitem', { name: 'last' })).toHaveFocus();
  });

  it('Escape closes the menu alone, the view behind never sees it, focus returns to the opener', () => {
    const onClose = vi.fn();
    const behind = vi.fn();
    document.addEventListener('keydown', behind);
    try {
      render(<Harness onClose={onClose} />);
      const opener = openMenu();
      fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
      expect(onClose).toHaveBeenCalledOnce();
      expect(behind).not.toHaveBeenCalled();
      expect(screen.queryByRole('menu')).toBeNull();
      expect(opener).toHaveFocus();
    } finally {
      document.removeEventListener('keydown', behind);
    }
  });

  it('Tab closes the menu and restores focus to the opener', () => {
    const onClose = vi.fn();
    render(<Harness onClose={onClose} />);
    const opener = openMenu();
    fireEvent.keyDown(document.activeElement!, { key: 'Tab' });
    expect(onClose).toHaveBeenCalledOnce();
    expect(screen.queryByRole('menu')).toBeNull();
    expect(opener).toHaveFocus();
  });
});
