import React, { useRef, useState } from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { useModalKeyboard } from './useModalKeyboard';

function Harness({ onClose }: { onClose: () => void }) {
  const [open, setOpen] = useState(false);
  const panelRef = useRef<HTMLDivElement>(null);
  return (
    <div>
      <button onClick={() => setOpen(true)}>opener</button>
      {open && <Modal panelRef={panelRef} onClose={() => { onClose(); setOpen(false); }} />}
    </div>
  );
}

function Modal({ panelRef, onClose }: {
  panelRef: React.RefObject<HTMLDivElement | null>;
  onClose: () => void;
}) {
  useModalKeyboard(panelRef, onClose);
  return (
    <div ref={panelRef} role="dialog" aria-modal="true">
      <button>first</button>
      <button tabIndex={-1}>roving</button>
      <button>last</button>
      <button tabIndex={-1}>roving-tail</button>
    </div>
  );
}

describe('useModalKeyboard', () => {
  it('Escape closes the modal alone, the view behind never sees it', () => {
    const onClose = vi.fn();
    const behind = vi.fn();
    document.addEventListener('keydown', behind);
    try {
      render(<Harness onClose={onClose} />);
      fireEvent.click(screen.getByRole('button', { name: 'opener' }));
      fireEvent.keyDown(document.activeElement ?? document, { key: 'Escape' });
      expect(onClose).toHaveBeenCalledOnce();
      expect(behind).not.toHaveBeenCalled();
      expect(screen.queryByRole('dialog')).toBeNull();
    } finally {
      document.removeEventListener('keydown', behind);
    }
  });

  it('moves focus in on open, traps Tab, restores focus on close', () => {
    render(<Harness onClose={vi.fn()} />);
    const opener = screen.getByRole('button', { name: 'opener' });
    opener.focus();
    fireEvent.click(opener);
    expect(screen.getByRole('button', { name: 'first' })).toHaveFocus();
    screen.getByRole('button', { name: 'last' }).focus();
    fireEvent.keyDown(document.activeElement ?? document, { key: 'Tab' });
    expect(screen.getByRole('button', { name: 'first' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement ?? document, { key: 'Tab', shiftKey: true });
    expect(screen.getByRole('button', { name: 'last' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement ?? document, { key: 'Escape' });
    expect(opener).toHaveFocus();
  });

  it('tabindex=-1 (roving) buttons are not trap ends', () => {
    render(<Harness onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'opener' }));
    // 'last' is the final Tab stop even though a roving button follows
    // it in the DOM: Tab wraps to 'first', Shift+Tab wraps back.
    screen.getByRole('button', { name: 'last' }).focus();
    fireEvent.keyDown(document.activeElement ?? document, { key: 'Tab' });
    expect(screen.getByRole('button', { name: 'first' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement ?? document, { key: 'Tab', shiftKey: true });
    expect(screen.getByRole('button', { name: 'last' })).toHaveFocus();
  });
});
