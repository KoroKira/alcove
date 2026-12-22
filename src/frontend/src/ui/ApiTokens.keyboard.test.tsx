import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ApiTokens from './ApiTokens';
import { ConfirmProvider, ToastProvider } from './primitives';

const tokens = [1, 2, 3, 4].map(n => ({
  id: `token-${n}`,
  name: `Jeton ${n}`,
  token_prefix: `prefix${n}`,
  scopes: ['pads:read'],
  created_at: '2026-12-01T10:00:00Z',
  expires_at: '2099-01-01T00:00:00Z',
  revoked_at: null,
  last_used_at: null,
}));

const json = (body: unknown, status = 200) => new Response(
  status === 204 ? null : JSON.stringify(body),
  { status, headers: { 'Content-Type': 'application/json' } },
);

async function setup() {
  const fetchMock = vi.fn().mockResolvedValueOnce(json(tokens));
  vi.stubGlobal('fetch', fetchMock);
  const { container } = render(
    <ToastProvider>
      <ConfirmProvider>
        <ApiTokens />
      </ConfirmProvider>
    </ToastProvider>,
  );
  await screen.findByText('Jeton 1');
  const rows = Array.from(container.querySelectorAll<HTMLElement>('.api-tokens__item'));
  expect(rows).toHaveLength(4);
  return { container, rows, fetchMock };
}

afterEach(() => vi.unstubAllGlobals());

describe('ApiTokens keyboard navigation (#33)', () => {
  it('arrows walk the token rows, Home/End jump to the ends, focus only', async () => {
    const { rows, fetchMock } = await setup();
    expect(rows.every(row => row.tabIndex === -1)).toBe(true);

    const revokeBtn = screen.getByRole('button', { name: 'apiTokens.revoke:Jeton 2' });
    revokeBtn.focus();
    fireEvent.keyDown(revokeBtn, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[2]);
    fireEvent.keyDown(rows[2]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[3]);
    fireEvent.keyDown(rows[3]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(rows[2]);
    fireEvent.keyDown(rows[2]!, { key: 'Home' });
    expect(document.activeElement).toBe(rows[0]);
    fireEvent.keyDown(rows[0]!, { key: 'End' });
    expect(document.activeElement).toBe(rows.at(-1));

    const mutations = fetchMock.mock.calls.filter(([, init]) => {
      const method = (init as RequestInit | undefined)?.method;
      return method && method !== 'GET';
    });
    expect(mutations).toHaveLength(0);
  });

  it('does not wrap around at either end', async () => {
    const { rows } = await setup();
    rows[0]!.focus();
    fireEvent.keyDown(rows[0]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(rows[0]);
    rows.at(-1)!.focus();
    fireEvent.keyDown(rows.at(-1)!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows.at(-1));
  });

  it('arrows inside a row checkbox stay with the field', async () => {
    const { rows } = await setup();
    const checkbox = rows[1]!.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    checkbox.focus();
    fireEvent.keyDown(checkbox, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(checkbox);
  });

  it('focus lands on the next row after revoking a token', async () => {
    const { rows, fetchMock } = await setup();
    fetchMock.mockResolvedValueOnce(json(null, 204));
    rows[1]!.focus();
    fireEvent.click(screen.getByRole('button', { name: 'apiTokens.revoke:Jeton 2' }));
    fireEvent.click(await screen.findByRole('button', { name: 'apiTokens.revokeConfirm' }));
    await waitFor(() => expect(screen.getByText('apiTokens.revoked')).toBeInTheDocument());
    await waitFor(() => expect(document.activeElement).toBe(rows[2]));
  });

  it('focus lands on the previous row after revoking the last token', async () => {
    const { rows, fetchMock } = await setup();
    fetchMock.mockResolvedValueOnce(json(null, 204));
    rows.at(-1)!.focus();
    fireEvent.click(screen.getByRole('button', { name: 'apiTokens.revoke:Jeton 4' }));
    fireEvent.click(await screen.findByRole('button', { name: 'apiTokens.revokeConfirm' }));
    await waitFor(() => expect(screen.getByText('apiTokens.revoked')).toBeInTheDocument());
    await waitFor(() => expect(document.activeElement).toBe(rows[2]));
  });
});
