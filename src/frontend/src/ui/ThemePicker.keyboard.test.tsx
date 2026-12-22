import { act, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ThemePicker from './ThemePicker';

// Card order (DOM, across sections): 0 Alcove Clair, 1 Alcove Sombre,
// 2..13 community presets (3-col grid), 14..16 gallery, 17.. custom.
function seedCustomThemes() {
  const mk = (id: string, name: string, dark: boolean) => ({
    id, name, dark, source: 'imported',
    vars: { '--ap-bg0': dark ? '#1e1e2e' : '#eff1f5', '--ap-text0': dark ? '#cdd6f4' : '#4c4f69', '--ap-accent': '#534ab7' },
  });
  localStorage.setItem('alcove-custom-themes', JSON.stringify([
    mk('custom-preuve-1', 'Preuve custom 1', false),
    mk('custom-preuve-2', 'Preuve custom 2', true),
  ]));
}

function setup(currentThemeId = 'pad-light') {
  seedCustomThemes();
  const onSelect = vi.fn();
  const onClose = vi.fn();
  const { container, unmount } = render(
    <ThemePicker
      currentThemeId={currentThemeId}
      onClose={onClose}
      onSelect={onSelect}
      onOpenBuilder={() => {}}
    />,
  );
  const mains = Array.from(container.querySelectorAll<HTMLElement>('.theme-picker__card-main'));
  expect(mains).toHaveLength(19);
  return { container, mains, onSelect, onClose, unmount };
}

const focus = (el: HTMLElement) => act(() => el.focus());

afterEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
});

describe('ThemePicker keyboard navigation (#33)', () => {
  it('roving tabindex: only the active card is in the Tab order', () => {
    const { mains } = setup('pad-dark');
    expect(mains.map(m => m.tabIndex)).toEqual(
      mains.map((_, i) => (i === 1 ? 0 : -1)),
    );
    // No interactive element nested inside a button any more.
    expect(document.querySelectorAll('button button, button [role="button"]')).toHaveLength(0);
  });

  it('arrows walk the grid across sections, Home/End jump, focus only', () => {
    const { mains, onSelect } = setup();
    focus(mains[2]!);
    fireEvent.keyDown(mains[2]!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(mains[3]);
    fireEvent.keyDown(mains[3]!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(mains[4]);
    fireEvent.keyDown(mains[4]!, { key: 'ArrowLeft' });
    expect(document.activeElement).toBe(mains[3]);
    // Down/up one row in the 3-column community grid.
    fireEvent.keyDown(mains[3]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(mains[6]);
    fireEvent.keyDown(mains[6]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(mains[3]);
    // Cross-section: brand grid is 2 columns, Down from Clair lands
    // on the first community card; Right crosses brand -> community.
    focus(mains[0]!);
    fireEvent.keyDown(mains[0]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(mains[2]);
    focus(mains[1]!);
    fireEvent.keyDown(mains[1]!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(mains[2]);
    fireEvent.keyDown(mains[2]!, { key: 'End' });
    expect(document.activeElement).toBe(mains.at(-1));
    fireEvent.keyDown(mains.at(-1)!, { key: 'Home' });
    expect(document.activeElement).toBe(mains[0]);
    // Focus only: nothing applied while arrowing.
    expect(onSelect).not.toHaveBeenCalled();
    expect(localStorage.getItem('alcove-theme')).toBeNull();
  });

  it('does not wrap around at either end', () => {
    const { mains } = setup();
    focus(mains[0]!);
    fireEvent.keyDown(mains[0]!, { key: 'ArrowLeft' });
    expect(document.activeElement).toBe(mains[0]);
    fireEvent.keyDown(mains[0]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(mains[0]);
    const last = mains.at(-1)!;
    focus(last);
    fireEvent.keyDown(last, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(last);
    fireEvent.keyDown(last, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(last);
  });

  it('Enter applies the focused theme', async () => {
    const user = userEvent.setup();
    const { mains, onSelect } = setup();
    focus(mains[0]!);
    await user.keyboard('{ArrowRight}');
    expect(document.activeElement).toBe(mains[1]);
    expect(onSelect).not.toHaveBeenCalled();
    await user.keyboard('{Enter}');
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ id: 'pad-dark' }));
    expect(localStorage.getItem('alcove-theme')).toBe('pad-dark');
  });

  it('export/delete actions join the Tab order only on the roving card', async () => {
    const user = userEvent.setup();
    const { mains } = setup();
    const exports_ = screen.getAllByRole('button', { name: 'themePicker.export' });
    const deletes = screen.getAllByRole('button', { name: 'themePicker.deletePreset' });
    expect(exports_).toHaveLength(5); // 3 gallery + 2 custom
    expect(deletes).toHaveLength(2);
    // Roving card is Alcove Clair (no actions): no action is tabbable.
    expect([...exports_, ...deletes].every(b => b.tabIndex === -1)).toBe(true);
    // Arrow to the last custom card, then Tab reaches export, delete.
    focus(mains[0]!);
    await user.keyboard('{End}');
    expect(document.activeElement).toBe(mains.at(-1));
    await user.tab();
    expect(document.activeElement).toBe(exports_.at(-1));
    await user.tab();
    expect(document.activeElement).toBe(deletes.at(-1));
    // Arrows still navigate from an action button.
    await user.keyboard('{Home}');
    expect(document.activeElement).toBe(mains[0]);
  });

  it('focus lands on the previous card after deleting the last custom theme', async () => {
    const user = userEvent.setup();
    const { container, mains } = setup();
    focus(mains[0]!);
    await user.keyboard('{End}');
    await user.tab(); // export
    await user.tab(); // delete
    await user.keyboard('{Enter}');
    const after = Array.from(container.querySelectorAll<HTMLElement>('.theme-picker__card-main'));
    expect(after).toHaveLength(18);
    expect(document.activeElement).toBe(after.at(-1));
    expect(screen.queryByText('Preuve custom 2')).toBeNull();
  });

  it('Escape closes and restores focus to the opener', async () => {
    const user = userEvent.setup();
    const opener = document.createElement('button');
    opener.textContent = 'Apparence';
    document.body.appendChild(opener);
    focus(opener);
    const { onClose, unmount } = setup();
    await user.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalledTimes(1);
    unmount();
    expect(document.activeElement).toBe(opener);
    opener.remove();
  });
});
