import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import NotificationCenter from './NotificationCenter';

const NOTIFS = [1, 2, 3, 4].map(i => ({
  id: `n${i}`,
  type: 'agent_write',
  actor_user_id: 'u1',
  actor_type: 'agent',
  pad_id: `pad-${i}`,
  payload: { pad_name: `Pad ${i}`, action: 'created', count: 1 },
  read_at: null,
  created_at: '2026-12-21T20:00:00Z',
}));

class FakeWebSocket {
  onmessage: (() => void) | null = null;
  onerror: (() => void) | null = null;
  close() { /* noop */ }
}

beforeEach(() => {
  vi.stubGlobal('WebSocket', FakeWebSocket);
  vi.stubGlobal('fetch', vi.fn(async (url: string) => ({
    ok: true,
    json: async () => (url.startsWith('/api/notifications?')
      ? { notifications: NOTIFS, unread_count: NOTIFS.length }
      : { preferences: {} }),
  })));
});
afterEach(() => vi.unstubAllGlobals());

async function openPanel(onOpenPad = vi.fn()) {
  const { container } = render(<NotificationCenter onOpenPad={onOpenPad} />);
  fireEvent.click(await screen.findByRole('button', { name: /notifications\.bellUnread/ }));
  const items = Array.from(container.querySelectorAll<HTMLElement>('.notif-center__item'));
  expect(items).toHaveLength(NOTIFS.length);
  return { container, items, onOpenPad };
}

describe('NotificationCenter keyboard list (#33)', () => {
  it('arrows walk the items, Home/End jump to the ends, focus only', async () => {
    const { items, onOpenPad } = await openPanel();

    items[0]!.focus();
    fireEvent.keyDown(items[0]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(items[1]);
    fireEvent.keyDown(items[1]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(items[2]);
    fireEvent.keyDown(items[2]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(items[1]);
    fireEvent.keyDown(items[1]!, { key: 'End' });
    expect(document.activeElement).toBe(items.at(-1));
    fireEvent.keyDown(items.at(-1)!, { key: 'Home' });
    expect(document.activeElement).toBe(items[0]);
    // Navigation never opens or marks anything read.
    expect(onOpenPad).not.toHaveBeenCalled();
  });

  it('does not wrap around at either end', async () => {
    const { items } = await openPanel();

    items[0]!.focus();
    fireEvent.keyDown(items[0]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(items[0]);
    items.at(-1)!.focus();
    fireEvent.keyDown(items.at(-1)!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(items.at(-1));
  });

  it('header, preferences and mark-all controls stay in the panel', async () => {
    await openPanel();
    expect(screen.getByRole('button', { name: 'notifications.preferences' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'notifications.close' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /notifications\.markAllRead/ })).toBeInTheDocument();
  });
});
