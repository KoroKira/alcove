import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AgentJournal from './AgentJournal';

const entries = [1, 2, 3, 4].map(n => ({
  id: `e${n}`, at: '2026-12-18T05:00:00Z', key_kind: 'mcp', key_id: 'key-1',
  key_name: 'Codex personnel', tool: `outil_${n}`, result: 'success',
  pad_id: `pad-${n}`, pad_title: `Notes ${n}`,
  diff_url: `/pad/pad-${n}?history=v${n}`, error_code: null, event_hash: 'a'.repeat(64),
}));
const keys = [{ kind: 'mcp', id: 'key-1', name: 'Codex personnel', revoked: false }];
const response = (body: unknown, status = 200) => ({
  ok: status < 400, status, json: async () => body,
  blob: async () => new Blob(['{}'], { type: 'application/json' }),
} as Response);

async function setup() {
  const fetchMock = vi.fn().mockResolvedValue(response({ entries, keys }));
  vi.stubGlobal('fetch', fetchMock);
  const { container } = render(<AgentJournal />);
  await screen.findByText('outil_1');
  const rows = Array.from(container.querySelectorAll<HTMLElement>('.agent-journal__entry'));
  expect(rows).toHaveLength(4);
  return { container, rows, fetchMock };
}

afterEach(() => vi.unstubAllGlobals());

describe('AgentJournal keyboard navigation (#33)', () => {
  it('arrows walk the journal rows, Home/End jump to the ends, focus only', async () => {
    const { rows, fetchMock } = await setup();
    expect(rows.every(row => row.tabIndex === -1)).toBe(true);

    const link = screen.getByRole('link', { name: 'Notes 2' });
    link.focus();
    fireEvent.keyDown(link, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[2]);
    fireEvent.keyDown(rows[2]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[3]);
    fireEvent.keyDown(rows[3]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(rows[2]);
    fireEvent.keyDown(rows[2]!, { key: 'Home' });
    expect(document.activeElement).toBe(rows[0]);
    fireEvent.keyDown(rows[0]!, { key: 'End' });
    expect(document.activeElement).toBe(rows.at(-1));
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('does not wrap around at either end', async () => {
    const { rows } = await setup();
    rows[0]!.focus();
    fireEvent.keyDown(rows[0]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(rows[0]);
    rows.at(-1)!.focus();
    fireEvent.keyDown(rows.at(-1)!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows.at(-1));
  });

  it('modified arrows and arrows in the filter selects do not move rows', async () => {
    const { container, rows } = await setup();
    rows[1]!.focus();
    fireEvent.keyDown(rows[1]!, { key: 'ArrowDown', ctrlKey: true });
    expect(document.activeElement).toBe(rows[1]);
    const select = container.querySelector<HTMLElement>('.ap-select button, .ap-select select');
    expect(select).not.toBeNull();
    select!.focus();
    fireEvent.keyDown(select!, { key: 'ArrowDown' });
    expect(rows.includes(document.activeElement as HTMLElement)).toBe(false);
  });
});
