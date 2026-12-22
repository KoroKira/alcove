import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { invalidateSharedGet } from '../lib/sharedRequest';
import NotificationCenter from './NotificationCenter';

const shareNotif = {
  id: 'n1',
  type: 'pad_shared',
  actor_user_id: 'u2',
  actor_type: 'user',
  pad_id: 'pad-1',
  payload: { pad_name: 'Thermo', role: 'editor', actor_name: 'Ada' },
  read_at: null,
  created_at: '2026-12-15T10:00:00Z',
};
const agentNotif = {
  id: 'n2',
  type: 'agent_write',
  actor_user_id: 'u1',
  actor_type: 'agent',
  pad_id: 'pad-2',
  payload: { pad_name: 'Agent pad', action: 'updated', count: 3 },
  read_at: null,
  created_at: '2026-12-15T11:00:00Z',
};

class FakeWebSocket {
  onmessage: (() => void) | null = null;
  onerror: (() => void) | null = null;
  close() { /* noop */ }
}

beforeEach(() => {
  vi.stubGlobal('WebSocket', FakeWebSocket);
});
afterEach(() => vi.unstubAllGlobals());

function mockFetch() {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.startsWith('/api/notifications?')) {
      return { ok: true, json: async () => ({ notifications: [agentNotif, shareNotif], unread_count: 2 }) };
    }
    if (url === '/api/notifications/preferences' && (!init || init.method === undefined)) {
      return { ok: true, json: async () => ({ preferences: { pad_shared: true, agent_write: true } }) };
    }
    return { ok: true, json: async () => ({ preferences: { pad_shared: true, agent_write: false } }) };
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('NotificationCenter', () => {
  it('shows the unread badge and lists share + agent notifications', async () => {
    mockFetch();
    render(<NotificationCenter onOpenPad={vi.fn()} />);
    const bell = await screen.findByRole('button', { name: /notifications\.bellUnread/ });
    expect(bell).toHaveTextContent('2');
    fireEvent.click(bell);
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    // Global i18n mock returns keys with interpolation appended.
    expect(screen.getByText(/notifications\.agentUpdated/)).toBeInTheDocument();
    expect(screen.getByText(/notifications\.padShared/)).toBeInTheDocument();
    expect(screen.getByText('notifications.agent')).toBeInTheDocument();
  });

  it('marks a notification read and opens its pad on click', async () => {
    const fetchMock = mockFetch();
    const onOpenPad = vi.fn();
    render(<NotificationCenter onOpenPad={onOpenPad} />);
    fireEvent.click(await screen.findByRole('button', { name: /notifications\.bellUnread/ }));
    fireEvent.click(await screen.findByText(/notifications\.padShared/));
    await waitFor(() => expect(onOpenPad).toHaveBeenCalledWith('pad-1'));
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/notifications/n1/read',
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('toggles a per-type preference', async () => {
    const fetchMock = mockFetch();
    render(<NotificationCenter />);
    fireEvent.click(await screen.findByRole('button', { name: /notifications\.bellUnread/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'notifications.preferences' }));
    const checkbox = await screen.findByLabelText('notifications.type.agent_write');
    fireEvent.click(checkbox);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/notifications/preferences',
      expect.objectContaining({ method: 'PUT' }),
    ));
  });

  it('skips polling while the tab is hidden and catches up on return', async () => {
    const hidden = vi.spyOn(Document.prototype, 'hidden', 'get');
    try {
      vi.useFakeTimers();
      const fetchMock = mockFetch();
      invalidateSharedGet('/api/notifications?limit=50');
      await act(async () => { render(<NotificationCenter />); });
      const calls = () => fetchMock.mock.calls.filter(([url]) => String(url).startsWith('/api/notifications?')).length;
      const before = calls();
      hidden.mockReturnValue(true);
      await vi.advanceTimersByTimeAsync(3 * 60_000);
      expect(calls()).toBe(before);
      hidden.mockReturnValue(false);
      await act(async () => { fireEvent(document, new Event('visibilitychange')); });
      expect(calls()).toBe(before + 1);
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
      expect(calls()).toBe(before + 2);
    } finally {
      cleanup();
      invalidateSharedGet('/api/notifications?limit=50');
      hidden.mockRestore();
      vi.useRealTimers();
    }
  });
});
