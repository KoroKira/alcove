import { afterEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import AIPanel from './AIPanel';
import { ConfirmProvider, ToastProvider } from './primitives';

// Same friction as ChatView: the panel trash button deleted the AI
// conversation immediately, with no confirmation and no feedback.

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), {
  status, headers: { 'Content-Type': 'application/json' },
});

function mockNetwork() {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes('/api/ai/chat/preamble')) return json({ system: '', default_model: 'llama3.2' });
    if (url.includes('/api/ai/ollama/api/tags')) return json({ models: [{ name: 'llama3.2', size: 0, modified_at: '' }] });
    if (url.endsWith('/api/ai/conversations') && (init?.method ?? 'GET') === 'GET') {
      return json({ conversations: [
        { id: 'c1', title: 'Plan du projet', updated_at: '2026-01-02T10:00:00Z', message_count: 2 },
      ] });
    }
    if (url.includes('/api/ai/conversations/') && init?.method === 'DELETE') return json({ deleted: true });
    if (url.includes('/api/ai/memory')) return json({ slots: [] });
    return json({});
  });
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  return fetchMock;
}

afterEach(() => vi.restoreAllMocks());

describe('AIPanel conversation deletion', () => {
  it('asks before deleting; cancel deletes nothing, confirm deletes', async () => {
    const fetchMock = mockNetwork();
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ToastProvider>
          <ConfirmProvider>
            <AIPanel onClose={vi.fn()} />
          </ConfirmProvider>
        </ToastProvider>
      </QueryClientProvider>,
    );

    await user.click(await screen.findByRole('button', { name: /ai.convHistory/ }));
    await screen.findByText('Plan du projet');

    await user.click(screen.getByRole('button', { name: 'ai.convDelete' }));
    const dialog = screen.getByRole('dialog', { name: 'ai.convDeleteTitle:Plan du projet' });
    await user.click(within(dialog).getByRole('button', { name: 'common.cancel' }));
    expect(fetchMock.mock.calls.some(([, init]) => (init as RequestInit | undefined)?.method === 'DELETE')).toBe(false);

    await user.click(screen.getByRole('button', { name: 'ai.convDelete' }));
    const dialog2 = screen.getByRole('dialog', { name: 'ai.convDeleteTitle:Plan du projet' });
    await user.click(within(dialog2).getByRole('button', { name: 'ai.convDelete' }));

    expect(await screen.findByText('ai.convDeleted')).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url, init]) =>
      String(url) === '/api/ai/conversations/c1'
      && (init as RequestInit | undefined)?.method === 'DELETE')).toBe(true);
  });
});
