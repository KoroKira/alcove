import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import CaptureInbox from './CaptureInbox';

const response = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body } as Response);

const emptyInboxPage = { items: [], next_cursor: null, has_more: false };
const agentStatus = { enabled: true, revoked_at: null, usage: { daily_call_limit: 200, calls_today: 0 } };

const proposal = {
  id: 'entry-1', source_id: 'src-1', source_label: 'Blog suivi',
  title: 'Article suivi', canonical_url: 'https://example.com/a', discovered_at: null,
};

function setup(sourceProposals: unknown[] = []) {
  const fetchMock = vi.fn((url: string) => {
    if (url.startsWith('/api/inbox/agent')) return Promise.resolve(response(agentStatus));
    if (url.startsWith('/api/inbox')) {
      return Promise.resolve(response({ ...emptyInboxPage, source_proposals: sourceProposals }));
    }
    return Promise.resolve(response({}));
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<CaptureInbox onClose={() => {}} />);
  return fetchMock;
}
afterEach(() => vi.unstubAllGlobals());

describe('CaptureInbox source proposals (#506)', () => {
  it('lists a followed-source proposal and captures it on explicit gesture', async () => {
    const fetchMock = setup([proposal]);
    await screen.findByText('Article suivi');
    expect(screen.getByText('captureInbox.sourceProposalFrom:Blog suivi')).toBeInTheDocument();

    fetchMock.mockImplementationOnce(() => Promise.resolve(response({ pad: { id: 'pad-1' } })));
    fireEvent.click(screen.getByRole('button', { name: 'sourceFeeds.entryCapture' }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/sources/entries/entry-1/capture',
      expect.objectContaining({ method: 'POST' }),
    ));
    await waitFor(() => expect(screen.queryByText('Article suivi')).not.toBeInTheDocument());
  });

  it('shows no source-proposals section when there is nothing new', async () => {
    setup([]);
    await screen.findByText('captureInbox.emptyDescription');
    expect(screen.queryByText('captureInbox.sourceProposalsTitle')).not.toBeInTheDocument();
  });
});
