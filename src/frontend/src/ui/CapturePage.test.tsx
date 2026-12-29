import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import CapturePage from './CapturePage';

const auth = vi.hoisted(() => ({ isAuthenticated: true, isLoading: false }));
vi.mock('../hooks/useAuthStatus', () => ({
  useAuthStatus: () => auth,
}));

const json = (body: unknown, status = 201) => new Response(JSON.stringify(body), {
  status,
  headers: { 'Content-Type': 'application/json' },
});

const captured = {
  pad: { id: 'pad-1', display_name: 'Article capturé' },
  fetched: true,
};

function goto(path: string) {
  window.history.replaceState({}, '', path);
}

afterEach(() => {
  vi.unstubAllGlobals();
  auth.isAuthenticated = true;
  auth.isLoading = false;
  goto('/');
});

describe('CapturePage', () => {
  it('auto-captures when arriving from the bookmarklet', async () => {
    goto('/capture?url=https%3A%2F%2Fexample.com%2Fa&title=Article');
    const fetchMock = vi.fn().mockResolvedValue(json(captured));
    vi.stubGlobal('fetch', fetchMock);
    render(<CapturePage />);

    expect(await screen.findByText('capture.saved')).toBeInTheDocument();
    expect(screen.getByText('Article capturé')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [path, init] = fetchMock.mock.calls[0]!;
    expect(path).toBe('/api/v1/capture');
    expect(JSON.parse(init.body)).toEqual({ url: 'https://example.com/a', title: 'Article' });
    // Idempotent: a reload replays instead of duplicating.
    expect(init.headers['Idempotency-Key']).toMatch(/^capture-page-/);
    expect(screen.getByRole('link', { name: /capture\.openPad/ })).toHaveAttribute(
      'href', '/pad/pad-1',
    );
  });

  it('shows a manual form on a bare visit and captures text', async () => {
    goto('/capture');
    const fetchMock = vi.fn().mockResolvedValue(json(captured));
    vi.stubGlobal('fetch', fetchMock);
    render(<CapturePage />);

    fireEvent.change(screen.getByLabelText(/capture\.textLabel/), {
      target: { value: 'Une idée à garder' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'capture.save' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(JSON.parse(fetchMock.mock.calls[0]![1].body)).toEqual({ text: 'Une idée à garder' });
    expect(await screen.findByText('capture.saved')).toBeInTheDocument();
  });

  it('does not capture while logged out, and keeps the draft visible', async () => {
    goto('/capture?url=https%3A%2F%2Fexample.com%2Fa&title=Article');
    auth.isAuthenticated = false;
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    render(<CapturePage />);

    expect(await screen.findByText('capture.loginRequired')).toBeInTheDocument();
    expect(screen.getByText('Article')).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('PWA share preview', () => {
  it('reviews an Android share and creates a private pad only on confirmation', async () => {
    goto('/capture/share?title=Test&text=Note+https%3A%2F%2Fexample.org%2Fa');
    const request = vi.fn().mockResolvedValue(json({ ...captured, fetched: false }));
    vi.stubGlobal('fetch', request);
    render(<CapturePage />);
    expect(screen.getByDisplayValue('https://example.org/a')).toBeInTheDocument();
    expect(request).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('shareCapture.folder'), { target: { value: 'Notes' } });
    fireEvent.change(screen.getByLabelText('shareCapture.tags'), { target: { value: 'one, two' } });
    fireEvent.click(screen.getByRole('button', { name: 'capture.save' }));
    expect(await screen.findByText('capture.saved')).toBeInTheDocument();
    expect(JSON.parse(request.mock.calls[0]![1].body)).toEqual({
      source: 'share-target', title: 'Test', text: 'Note https://example.org/a',
      url: 'https://example.org/a', folder: 'Notes', tags: ['one', 'two'],
    });
    expect(screen.getByRole('link', { name: /capture.openPad/ })).toHaveAttribute('href', '/pad/pad-1');
  });

  it.each(['url=javascript:alert(1)', 'url=data:,x', 'image=x', 'text=data:image/png,abc',
    'title=' + 'x'.repeat(101), 'text=' + 'x'.repeat(4001), 'url=https://example.org/' + 'a'.repeat(2048)])(
    'blocks invalid share #%#', query => {
      goto('/capture/share?' + query);
      const request = vi.fn();
      vi.stubGlobal('fetch', request);
      render(<CapturePage />);
      expect(screen.getByRole('alert')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'capture.save' })).toBeDisabled();
      expect(request).not.toHaveBeenCalled();
    },
  );

  it('requires login and ignores redirect parameters', () => {
    goto('/capture/share?text=demo&next=https://example.org');
    auth.isAuthenticated = false;
    render(<CapturePage />);
    expect(screen.getByText('capture.loginRequired')).toBeInTheDocument();
    expect(screen.getByRole('link')).toHaveAttribute('href', '/');
  });
});
