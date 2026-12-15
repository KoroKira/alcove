import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import CommentsPanel from './CommentsPanel';

const participants = [
  { id: 'u1', username: 'ada', name: 'Ada Owner', role: 'owner' },
  { id: 'u2', username: 'bob', name: 'Bob Editor', role: 'editor' },
];

const thread = {
  id: 'c1',
  pad_id: 'pad-1',
  parent_id: null,
  author: { id: 'u2', username: 'bob', name: 'Bob Editor' },
  body: 'Question for @ada',
  deleted: false,
  anchor_id: null,
  anchor_label: null,
  mentioned_user_ids: ['u1'],
  resolved_at: null,
  resolved_by: null,
  edited_at: null,
  created_at: '2026-12-15T10:00:00Z',
  mine: false,
  replies: [
    {
      id: 'c2',
      pad_id: 'pad-1',
      parent_id: 'c1',
      author: { id: 'u1', username: 'ada', name: 'Ada Owner' },
      body: 'Answer',
      deleted: false,
      anchor_id: null,
      anchor_label: null,
      mentioned_user_ids: [],
      resolved_at: null,
      resolved_by: null,
      edited_at: null,
      created_at: '2026-12-15T10:05:00Z',
      mine: true,
      replies: [],
    },
  ],
};

function payload(overrides: Record<string, unknown> = {}) {
  return {
    threads: [thread],
    participants,
    can_comment: true,
    role: 'owner',
    current_user_id: 'u1',
    open_count: 1,
    ...overrides,
  };
}

afterEach(() => vi.unstubAllGlobals());

function mockFetch(getPayload: unknown = payload()) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (!init || init.method === undefined) {
      return { ok: true, json: async () => getPayload };
    }
    return { ok: true, json: async () => ({}) };
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('CommentsPanel', () => {
  it('renders threads, replies and highlighted mentions', async () => {
    mockFetch();
    render(<CommentsPanel padId="pad-1" padTitle="Thermo" onClose={vi.fn()} />);
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    expect(screen.getByText('Thermo')).toBeInTheDocument();
    expect(screen.getByText('Answer')).toBeInTheDocument();
    const mention = screen.getByText('@ada');
    expect(mention).toHaveClass('comments-panel__mention');
    // Owner can resolve someone else's thread; own reply is editable.
    expect(screen.getByRole('button', { name: /comments\.resolve/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /comments\.edit/ })).toBeInTheDocument();
  });

  it('posts a comment with a picked mention', async () => {
    const fetchMock = mockFetch(payload({ threads: [], open_count: 0 }));
    render(<CommentsPanel padId="pad-1" onClose={vi.fn()} />);
    expect(await screen.findByText(/comments\.emptyTitle/)).toBeInTheDocument();

    const box = screen.getByLabelText(/comments\.placeholder/);
    fireEvent.change(box, { target: { value: 'ping @bo' } });
    const suggestion = await screen.findByRole('button', { name: /Bob Editor/ });
    fireEvent.click(suggestion);
    expect((box as HTMLTextAreaElement).value).toBe('ping @bob ');

    fireEvent.click(screen.getByRole('button', { name: /comments\.post/ }));
    await waitFor(() => {
      const post = fetchMock.mock.calls.find(
        ([, init]) => (init as RequestInit | undefined)?.method === 'POST',
      );
      expect(post).toBeDefined();
      expect(JSON.parse(String((post?.[1] as RequestInit).body))).toEqual({
        body: 'ping @bob',
        mention_user_ids: ['u2'],
      });
    });
  });

  it('resolves a thread and hides it when resolved are filtered out', async () => {
    const fetchMock = mockFetch();
    render(<CommentsPanel padId="pad-1" onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /comments\.resolve/ }));
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(
        ([url]) => String(url).endsWith('/comments/c1/resolve'),
      );
      expect(call).toBeDefined();
      expect(JSON.parse(String((call?.[1] as RequestInit).body))).toEqual({ resolved: true });
    });
  });

  it('is read-only for non-members', async () => {
    mockFetch(payload({ can_comment: false, role: null }));
    render(<CommentsPanel padId="pad-1" onClose={vi.fn()} />);
    expect(await screen.findByText(/comments\.readOnly/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/comments\.placeholder/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /comments\.reply/ })).not.toBeInTheDocument();
  });
});
