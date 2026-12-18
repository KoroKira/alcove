import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AccountErasure from './AccountErasure';

vi.mock('../hooks/useAuthStatus', () => ({
  useAuthStatus: () => ({ user: { email: 'alice@example.test' } }),
}));

const json = (body: unknown, status = 200) => new Response(
  JSON.stringify(body),
  { status, headers: { 'Content-Type': 'application/json' } },
);

afterEach(() => vi.unstubAllGlobals());

describe('account erasure settings (#259)', () => {
  it('shows the preview and only arms deletion on the exact email', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(json({
        pads_deleted: 3, pads_transferred: 1,
        workspaces_deleted: 1, workspaces_transferred: 1,
      }))
      .mockResolvedValueOnce(json({ status: 'erased', keycloak_deleted: true }));
    vi.stubGlobal('fetch', fetchMock);
    render(<AccountErasure />);

    const button = await screen.findByRole('button', {
      name: /account\.erasureButton/,
    });
    expect(button).toBeDisabled();
    const input = screen.getByLabelText(/alice@example\.test/);
    fireEvent.change(input, { target: { value: 'alice' } });
    expect(button).toBeDisabled();
    fireEvent.change(input, { target: { value: 'Alice@Example.Test' } });
    expect(button).toBeEnabled();
    fireEvent.click(button);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(fetchMock.mock.calls[1]?.[0]).toBe('/api/users/me');
    expect(fetchMock.mock.calls[1]?.[1].method).toBe('DELETE');
    expect(await screen.findByText(/account\.erasureDone/))
      .toBeInTheDocument();
  });
});
