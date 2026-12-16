import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import GuestPage from './GuestPage';

// The lazy Excalidraw chunk is replaced by a marker that records the
// prepared scene it received; the real renderer is covered by the
// dev-instance screenshot check, not jsdom.
vi.mock('./GuestCanvasView', () => ({
  default: ({ scene }: { scene: { elements: { id?: string }[] } }) => (
    <div data-testid="guest-canvas-mock">
      {scene.elements.map(element => element.id).join(',')}
    </div>
  ),
}));

const pad = {
  id: 'pad-1', owner_id: 'u-owner', display_name: 'Thermo notes',
  created_at: null, updated_at: '2026-12-15T10:00:00Z',
  sharing_policy: 'whitelist', is_scratch: false, pad_type: 'document',
  tags: [], folder: null,
};

const json = (body: unknown, status = 200) => new Response(
  JSON.stringify(body),
  { status, headers: { 'Content-Type': 'application/json' } },
);

function resolvePayload(role: 'viewer' | 'commenter') {
  return {
    role,
    folder: null,
    pads: [pad],
    content: {
      pad_id: 'pad-1', pad_type: 'document', updated_at: pad.updated_at,
      data: { content: '# Capteur\n\nLecture **capillaire**.', format: 'markdown' },
    },
  };
}

const threads = [{
  id: 'c-1', pad_id: 'pad-1', parent_id: null,
  author: { id: null, username: '', name: 'Gwen', guest: true },
  body: 'Premier commentaire invité', deleted: false,
  anchor_id: null, anchor_label: null, anchor_quote: null,
  anchor_prefix: null, anchor_suffix: null, anchor_start: null,
  anchor_end: null, mentioned_user_ids: [],
  resolved_at: null, resolved_by: null, edited_at: null,
  created_at: '2026-12-15T11:00:00Z', mine: false, replies: [],
}];

function setup(role: 'viewer' | 'commenter') {
  window.history.pushState({}, '', '/guest#guest-token-123');
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.startsWith('/api/v1/share-links/resolve')) return json(resolvePayload(role));
    if (url.startsWith('/api/v1/share-links/comments') && init?.method === 'POST') {
      return json({ ...threads[0], id: 'c-2', body: 'Nouveau' }, 201);
    }
    if (url.startsWith('/api/v1/share-links/comments')) {
      return json({
        threads, participants: [], can_comment: role === 'commenter',
        role, current_user_id: null, open_count: 1,
      });
    }
    throw new Error(`unexpected fetch ${url}`);
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<GuestPage />);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.pushState({}, '', '/');
  window.localStorage.clear();
});

describe('GuestPage (#63)', () => {
  it('renders the pad read-only and sends the token in a header, not the URL', async () => {
    const fetchMock = setup('viewer');
    expect(await screen.findByText('Thermo notes')).toBeInTheDocument();
    expect(screen.getByText('Capteur')).toBeInTheDocument();
    expect(screen.getByText('Premier commentaire invité')).toBeInTheDocument();
    expect(screen.getByText('guest.guestBadge')).toBeInTheDocument();
    // Viewer link: no composer.
    expect(screen.queryByLabelText('guest.commentLabel')).toBeNull();
    expect(screen.getByText('guest.readOnlyComments')).toBeInTheDocument();
    const resolveCall = fetchMock.mock.calls.find(
      ([url]) => String(url).startsWith('/api/v1/share-links/resolve'),
    );
    expect(String(resolveCall?.[0])).not.toContain('guest-token-123');
    expect(resolveCall?.[1]?.headers).toMatchObject({
      'X-Share-Token': 'guest-token-123',
    });
  });

  it('lets a commenter link post under a typed name', async () => {
    const fetchMock = setup('commenter');
    await screen.findByText('Thermo notes');
    fireEvent.change(screen.getByLabelText(/guest\.nameLabel/), {
      target: { value: 'Camille' },
    });
    fireEvent.change(screen.getByLabelText('guest.commentLabel'), {
      target: { value: 'Nouveau' },
    });
    fireEvent.click(screen.getByText('comments.post'));
    await waitFor(() => {
      const post = fetchMock.mock.calls.find(
        ([url, init]) => String(url).startsWith('/api/v1/share-links/comments')
          && init?.method === 'POST',
      );
      expect(post).toBeDefined();
      expect(JSON.parse(String(post?.[1]?.body))).toEqual({
        pad_id: 'pad-1', body: 'Nouveau', guest_name: 'Camille', parent_id: null,
      });
      expect(post?.[1]?.headers).toMatchObject({ 'X-Share-Token': 'guest-token-123' });
    });
  });

  it('shows the invalid-link state on 404', async () => {
    window.history.pushState({}, '', '/guest#bad-token');
    vi.stubGlobal('fetch', vi.fn(async () => json(
      { detail: { code: 'not_found', message: 'Share link not found' } }, 404,
    )));
    render(<GuestPage />);
    expect(await screen.findByText('guest.invalidTitle')).toBeInTheDocument();
  });

  it('renders canvas shapes read-only through the lazy view, text kept as fallback', async () => {
    window.history.pushState({}, '', '/guest#canvas-token');
    const canvasPad = { ...pad, display_name: 'Schéma thermique', pad_type: 'canvas' };
    const fetchMock = vi.fn(async (url: string) => {
      if (url.startsWith('/api/v1/share-links/resolve')) {
        return json({
          role: 'viewer', folder: null, pads: [canvasPad],
          content: {
            pad_id: 'pad-1', pad_type: 'canvas', updated_at: pad.updated_at,
            data: {
              elements: [
                { id: 'rect-1', type: 'rectangle', x: 0, y: 0, width: 120, height: 60 },
                { id: 'label', type: 'text', x: 10, y: 10, text: 'Caloduc' },
              ],
              files: {},
            },
          },
        });
      }
      if (url.startsWith('/api/v1/share-links/comments')) {
        return json({
          threads: [], participants: [], can_comment: false,
          role: 'viewer', current_user_id: null, open_count: 0,
        });
      }
      throw new Error(`unexpected fetch ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<GuestPage />);
    const canvas = await screen.findByTestId('guest-canvas-mock');
    expect(canvas).toHaveTextContent('rect-1,label');
    expect(screen.getByText('guest.canvasNote')).toBeInTheDocument();
    // Accessible text version stays available under the canvas.
    expect(screen.getByText('guest.canvasTextVersion')).toBeInTheDocument();
    expect(screen.getByText('Caloduc')).toBeInTheDocument();
    // Viewer link on a canvas: still no composer, no editing surface.
    expect(screen.queryByLabelText('guest.commentLabel')).toBeNull();
  });

  it('does not mount the canvas view for a document pad', async () => {
    setup('viewer');
    expect(await screen.findByText('Thermo notes')).toBeInTheDocument();
    expect(screen.queryByTestId('guest-canvas-mock')).toBeNull();
  });

  it('lists folder pads, then opens one', async () => {
    window.history.pushState({}, '', '/guest#folder-token');
    const fetchMock = vi.fn(async (url: string) => {
      if (url === '/api/v1/share-links/resolve') {
        return json({ role: 'viewer', folder: 'Maker', pads: [pad], content: null });
      }
      if (url.startsWith('/api/v1/share-links/resolve?pad_id=')) {
        return json({ ...resolvePayload('viewer'), folder: 'Maker' });
      }
      if (url.startsWith('/api/v1/share-links/comments')) {
        return json({
          threads: [], participants: [], can_comment: false,
          role: 'viewer', current_user_id: null, open_count: 0,
        });
      }
      throw new Error(`unexpected fetch ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<GuestPage />);
    fireEvent.click(await screen.findByText('Thermo notes'));
    expect(await screen.findByText('Capteur')).toBeInTheDocument();
  });
});
