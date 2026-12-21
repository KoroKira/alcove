import React, { useState } from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { tabListKeyDown } from './useTabListKeyboard';

function Harness() {
  const [selected, setSelected] = useState('one');
  return (
    <div role="tablist" aria-label="modes" onKeyDown={tabListKeyDown}>
      {['one', 'two', 'three'].map(id => (
        <button
          key={id}
          role="tab"
          aria-selected={selected === id}
          tabIndex={selected === id ? 0 : -1}
          onClick={() => setSelected(id)}
        >
          {id}
        </button>
      ))}
    </div>
  );
}

describe('tabListKeyDown (ARIA tabs pattern)', () => {
  it('roving tabindex: only the selected tab is a Tab stop', () => {
    render(<Harness />);
    expect(screen.getByRole('tab', { name: 'one' })).toHaveAttribute('tabindex', '0');
    expect(screen.getByRole('tab', { name: 'two' })).toHaveAttribute('tabindex', '-1');
  });

  it('ArrowRight/ArrowLeft move focus and activate, wrapping at the ends', () => {
    render(<Harness />);
    screen.getByRole('tab', { name: 'one' }).focus();
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowRight' });
    expect(screen.getByRole('tab', { name: 'two' })).toHaveFocus();
    expect(screen.getByRole('tab', { name: 'two' })).toHaveAttribute('aria-selected', 'true');
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowLeft' });
    expect(screen.getByRole('tab', { name: 'one' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowLeft' });
    expect(screen.getByRole('tab', { name: 'three' })).toHaveFocus();
    expect(screen.getByRole('tab', { name: 'three' })).toHaveAttribute('aria-selected', 'true');
  });

  it('Home/End jump to the first/last tab', () => {
    render(<Harness />);
    screen.getByRole('tab', { name: 'two' }).focus();
    fireEvent.keyDown(document.activeElement!, { key: 'End' });
    expect(screen.getByRole('tab', { name: 'three' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'Home' });
    expect(screen.getByRole('tab', { name: 'one' })).toHaveFocus();
  });
});
