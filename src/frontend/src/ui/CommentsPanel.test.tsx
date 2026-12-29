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
  anchor_quote: null,
  anchor_prefix: null,
  anchor_suffix: null,
  anchor_start: null,
  anchor_end: null,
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
      anchor_quote: null,
      anchor_prefix: null,
      anchor_suffix: null,
      anchor_start: null,
      anchor_end: null,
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

  it('posts a selection-anchored thread and clears the pending anchor', async () => {
    const fetchMock = mockFetch(payload({ threads: [], open_count: 0 }));
    const onClearPendingAnchor = vi.fn();
    const onChanged = vi.fn();
    render(
      <CommentsPanel
        padId="pad-1"
        onClose={vi.fn()}
        pendingAnchor={{
          quote: 'le rendement chute de 12 %',
          prefix: 'transitoire, ',
          suffix: ' dès que',
          start: 42,
          end: 68,
        }}
        onClearPendingAnchor={onClearPendingAnchor}
        onChanged={onChanged}
      />,
    );
    expect(await screen.findByText(/le rendement chute de 12 %/)).toBeInTheDocument();
    const box = screen.getByLabelText(/comments\.placeholder/);
    fireEvent.change(box, { target: { value: 'Pourquoi ?' } });
    fireEvent.click(screen.getByRole('button', { name: /comments\.post/ }));
    await waitFor(() => {
      const post = fetchMock.mock.calls.find(
        ([, init]) => (init as RequestInit | undefined)?.method === 'POST',
      );
      expect(post).toBeDefined();
      expect(JSON.parse(String((post?.[1] as RequestInit).body))).toEqual({
        body: 'Pourquoi ?',
        mention_user_ids: [],
        anchor_quote: 'le rendement chute de 12 %',
        anchor_prefix: 'transitoire, ',
        anchor_suffix: ' dès que',
        anchor_start: 42,
        anchor_end: 68,
      });
      expect(onClearPendingAnchor).toHaveBeenCalled();
      expect(onChanged).toHaveBeenCalled();
    });
  });

  it('shows the anchored quote, locates on click, flags orphans', async () => {
    const anchored = {
      ...thread,
      anchor_id: 'text-selection',
      anchor_label: 'le rendement chute',
      anchor_quote: 'le rendement chute',
      anchor_prefix: '',
      anchor_suffix: '',
      anchor_start: 10,
      anchor_end: 28,
      replies: [],
    };
    mockFetch(payload({ threads: [anchored] }));
    const onLocateThread = vi.fn();
    const { rerender } = render(
      <CommentsPanel padId="pad-1" onClose={vi.fn()} onLocateThread={onLocateThread} />,
    );
    const quote = await screen.findByRole('button', { name: /le rendement chute/ });
    fireEvent.click(quote);
    expect(onLocateThread).toHaveBeenCalledWith('c1');
    expect(screen.queryByText(/comments\.anchorOrphan/)).not.toBeInTheDocument();

    rerender(
      <CommentsPanel
        padId="pad-1"
        onClose={vi.fn()}
        onLocateThread={onLocateThread}
        orphanThreadIds={['c1']}
      />,
    );
    expect(await screen.findByText(/comments\.anchorOrphan/)).toBeInTheDocument();
    // Orphan quote is no longer a locate button.
    expect(screen.queryByRole('button', { name: /le rendement chute/ }))
      .not.toBeInTheDocument();
  });

  it('is read-only for non-members', async () => {
    mockFetch(payload({ can_comment: false, role: null }));
    render(<CommentsPanel padId="pad-1" onClose={vi.fn()} />);
    expect(await screen.findByText(/comments\.readOnly/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/comments\.placeholder/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /comments\.reply/ })).not.toBeInTheDocument();
  });
});

it('saves an exact highlight with a note, and shows orphan snapshots without a locate action', async () => {
  const draft = { quote: 'First', prefix: '', suffix: ' page', start: 0, end: 5 };
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => ({
    ok: true, json: async () => url.endsWith('/comments') ? payload()
      : [{ ...draft, id: 'h', pad_id: 'p', title: 'Source', mine: true }],
  }));
  vi.stubGlobal('fetch', fetchMock);
  const changed = vi.fn();
  render(<CommentsPanel padId="p" pendingAnchor={draft} highlightDraft orphanThreadIds={['h']}
    onClose={vi.fn()} onChanged={changed} />);
  expect(await screen.findByText('comments.anchorOrphan')).toBeInTheDocument();
  expect(screen.queryByText('comments.anchorLocate')).toBeNull();
  fireEvent.change(await screen.findByLabelText('highlights.note'), { target: { value: 'memo' } });
  fireEvent.click(screen.getByText('highlights.add'));
  await waitFor(() => expect(changed).toHaveBeenCalled());
  const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
  expect(call?.[0]).toContain('/api/pad/p/highlights');
  expect(JSON.parse(String(call?.[1]?.body))).toEqual({ ...draft, comment: 'memo' });
});

it('searches owned pads, paginates and links to the source pad', async () => {
  const fetchMock = vi.fn(async (url: string) => ({
    ok: true, json: async () => url.endsWith('/comments') ? payload()
      : url.includes('/search?') ? {
        items: [{ id: 'h', pad_id: 'p2', title: 'Source', quote: 'Other pad', mine: false }],
        more: url.endsWith('page=0'),
      } : [],
  }));
  vi.stubGlobal('fetch', fetchMock);
  render(<CommentsPanel padId="p" onClose={vi.fn()} />);
  fireEvent.click(await screen.findByText('highlights.title'));
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'a&b' } });
  expect(await screen.findByText('Source')).toHaveAttribute('href', '/pad/p2');
  expect(screen.queryByText('highlights.remove')).toBeNull();
  fireEvent.click(screen.getByText('highlights.next'));
  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url.endsWith('q=a%26b&page=1'))).toBe(true));
});
