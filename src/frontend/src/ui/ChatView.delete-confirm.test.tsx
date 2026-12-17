import { afterEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ChatView from './ChatView';
import { ConfirmProvider, ToastProvider } from './primitives';

// Deleting an AI conversation used to fire on the trash click with no
// confirmation and no feedback (audit friction 2026-12-17).

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), {
  status, headers: { 'Content-Type': 'application/json' },
});

function mockNetwork(deleteStatus = 200) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith('/api/ai/conversations') && (init?.method ?? 'GET') === 'GET') {
      return json({ conversations: [
        { id: 'c1', title: 'Plan du projet', updated_at: '2026-01-02T10:00:00Z', message_count: 2 },
      ] });
    }
    if (url.includes('/api/ai/conversations/') && init?.method === 'DELETE') {
      return json(deleteStatus === 200 ? { deleted: true } : { detail: 'boom' }, deleteStatus);
    }
    if (url.includes('/api/ai/ollama/api/tags')) return json({ models: [{ name: 'llama3.2', size: 0, modified_at: '' }] });
    if (url.includes('/api/ai/chat/preamble')) return json({ system: '', default_model: 'llama3.2' });
    return json({});
  });
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  return fetchMock;
}

function renderChat() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ToastProvider>
        <ConfirmProvider>
          <ChatView onClose={vi.fn()} />
        </ConfirmProvider>
      </ToastProvider>
    </QueryClientProvider>,
  );
}

const deleteCalls = (fetchMock: ReturnType<typeof mockNetwork>) =>
  fetchMock.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === 'DELETE');

afterEach(() => vi.restoreAllMocks());

describe('ChatView conversation deletion', () => {
  it('asks before deleting, naming the conversation; cancel deletes nothing', async () => {
    const fetchMock = mockNetwork();
    const user = userEvent.setup();
    renderChat();

    await screen.findByText('Plan du projet');
    await user.click(screen.getByTitle('ai.convDelete'));

    const dialog = screen.getByRole('dialog', { name: 'ai.convDeleteTitle:Plan du projet' });
    expect(within(dialog).getByText('ai.convDeleteMessage')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'common.cancel' }));

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(deleteCalls(fetchMock)).toHaveLength(0);
  });

  it('deletes only after confirmation and confirms with a toast', async () => {
    const fetchMock = mockNetwork();
    const user = userEvent.setup();
    renderChat();

    await screen.findByText('Plan du projet');
    await user.click(screen.getByTitle('ai.convDelete'));
    const dialog = screen.getByRole('dialog', { name: 'ai.convDeleteTitle:Plan du projet' });
    await user.click(within(dialog).getByRole('button', { name: 'ai.convDelete' }));

    expect(await screen.findByText('ai.convDeleted')).toBeInTheDocument();
    expect(deleteCalls(fetchMock)).toHaveLength(1);
    expect(String(deleteCalls(fetchMock)[0]?.[0])).toBe('/api/ai/conversations/c1');
  });

  it('shows an error toast, not success, when the DELETE fails', async () => {
    mockNetwork(500);
    const user = userEvent.setup();
    renderChat();

    await screen.findByText('Plan du projet');
    await user.click(screen.getByTitle('ai.convDelete'));
    const dialog = screen.getByRole('dialog', { name: 'ai.convDeleteTitle:Plan du projet' });
    await user.click(within(dialog).getByRole('button', { name: 'ai.convDelete' }));

    expect(await screen.findByText('ai.convDeleteFailed')).toBeInTheDocument();
    expect(screen.queryByText('ai.convDeleted')).not.toBeInTheDocument();
  });
});
