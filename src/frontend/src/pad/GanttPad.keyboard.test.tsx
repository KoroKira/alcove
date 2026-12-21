import { fireEvent, render } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import GanttPad from './GanttPad';

// Issue #33 audit 2026-12-21: Gantt task rows were Tab stops with
// Enter/Space only and the arrow keys did nothing, so reaching the
// 30th task meant 30 Tabs. Arrows/Home/End now walk the list (focus
// only, like the sidebar file list); Enter still opens the detail.

const tasks = [0, 1, 2].map(i => ({
  id: `t${i}`, name: `Task ${i}`,
  start: '2026-12-21', end: '2026-12-28', progress: 0,
}));

const rows = (container: HTMLElement) =>
  Array.from(container.querySelectorAll<HTMLElement>('.gantt__row'));

describe('Gantt task list keyboard', () => {
  it('ArrowDown/ArrowUp/Home/End move focus between task rows', () => {
    const { container } = render(
      <GanttPad padId="gantt-kbd" data={{ tasks }} onDataChange={vi.fn()} />,
    );
    const [first, second, third] = rows(container) as [HTMLElement, HTMLElement, HTMLElement];
    first.focus();
    expect(document.activeElement).toBe(first);
    fireEvent.keyDown(first, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(second);
    fireEvent.keyDown(second, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(third);
    // Clamped at the end, no wrap.
    fireEvent.keyDown(third, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(third);
    fireEvent.keyDown(third, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(second);
    fireEvent.keyDown(second, { key: 'End' });
    expect(document.activeElement).toBe(third);
    fireEvent.keyDown(third, { key: 'Home' });
    expect(document.activeElement).toBe(first);
    fireEvent.keyDown(first, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(first);
  });

  it('arrows move focus only, Enter opens the detail', () => {
    const { container } = render(
      <GanttPad padId="gantt-kbd-enter" data={{ tasks }} onDataChange={vi.fn()} />,
    );
    const [first, second] = rows(container) as [HTMLElement, HTMLElement];
    first.focus();
    fireEvent.keyDown(first, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(second);
    expect(container.querySelector('.gantt__detail')).toBeNull();
    fireEvent.keyDown(second, { key: 'Enter' });
    expect(container.querySelector('.gantt__detail')).not.toBeNull();
  });
});
