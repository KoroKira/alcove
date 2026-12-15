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
  it('auto-captures when arriving from the bookmarklet / share target', async () => {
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
