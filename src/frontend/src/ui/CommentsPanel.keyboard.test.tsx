import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import CommentsPanel from './CommentsPanel';

function comment(id: string, body: string, replies: unknown[] = []) {
  return {
    id,
    pad_id: 'pad-1',
    parent_id: null,
    author: { id: 'u1', username: 'ada', name: 'Ada Owner' },
    body,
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
    created_at: '2026-12-21T22:00:00Z',
    mine: true,
    replies,
  };
}

const PAYLOAD = {
  threads: [
    comment('c1', 'First thread'),
    comment('c2', 'Second thread', [comment('c2r', 'Reply to second')]),
    comment('c3', 'Third thread'),
  ],
  participants: [{ id: 'u1', username: 'ada', name: 'Ada Owner', role: 'owner' }],
  can_comment: true,
  role: 'owner',
  current_user_id: 'u1',
  open_count: 3,
};

afterEach(() => vi.unstubAllGlobals());

async function openPanel() {
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => ({
    ok: true,
    json: async () => (init?.method ? {} : PAYLOAD),
  }));
  vi.stubGlobal('fetch', fetchMock);
  const { container } = render(<CommentsPanel padId="pad-1" onClose={vi.fn()} />);
  await screen.findByText('First thread');
  const comments = Array.from(
    container.querySelectorAll<HTMLElement>('.comments-panel__comment'),
  );
  // Reading order, replies included: c1, c2, c2r, c3.
  expect(comments).toHaveLength(4);
  return { container, comments, fetchMock };
}

describe('CommentsPanel keyboard navigation (#33)', () => {
  it('arrows walk threads and replies, Home/End jump to the ends, focus only', async () => {
    const { comments, fetchMock } = await openPanel();

    // No extra Tab stop: blocks are arrow-reachable only.
    expect(comments.every(c => c.tabIndex === -1)).toBe(true);

    // Entry point a keyboard user already has: an action button.
    const replyBtn = comments[0]!.querySelector('button')!;
    replyBtn.focus();
    fireEvent.keyDown(replyBtn, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(comments[1]);
    fireEvent.keyDown(comments[1]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(comments[2]); // the reply
    fireEvent.keyDown(comments[2]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(comments[3]);
    fireEvent.keyDown(comments[3]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(comments[2]);
    fireEvent.keyDown(comments[2]!, { key: 'Home' });
    expect(document.activeElement).toBe(comments[0]);
    fireEvent.keyDown(comments[0]!, { key: 'End' });
    expect(document.activeElement).toBe(comments.at(-1));

    // Navigation never mutates anything (no resolve/delete/reply POST).
    const mutations = fetchMock.mock.calls.filter(
      ([, init]) => (init as RequestInit | undefined)?.method,
    );
    expect(mutations).toHaveLength(0);
  });

  it('does not wrap around at either end', async () => {
    const { comments } = await openPanel();

    comments[0]!.focus();
    fireEvent.keyDown(comments[0]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(comments[0]);
    comments.at(-1)!.focus();
    fireEvent.keyDown(comments.at(-1)!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(comments.at(-1));
  });

  it('arrows inside a reply composer stay text editing', async () => {
    const { container, comments } = await openPanel();

    const replyBtn = Array.from(comments[0]!.querySelectorAll('button'))
      .find(b => b.textContent?.includes('comments.reply'))!;
    fireEvent.click(replyBtn);
    const box = container.querySelector<HTMLTextAreaElement>(
      '.comments-panel__reply-box textarea',
    )!;
    expect(box).not.toBeNull();
    box.focus();
    fireEvent.keyDown(box, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(box);
    fireEvent.keyDown(box, { key: 'Home' });
    expect(document.activeElement).toBe(box);
    fireEvent.keyDown(box, { key: 'End' });
    expect(document.activeElement).toBe(box);
  });
});
