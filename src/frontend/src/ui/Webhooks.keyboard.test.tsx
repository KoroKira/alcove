import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import Webhooks from './Webhooks';

const hooks = [1, 2, 3, 4].map(n => ({
  id: `hook-${n}`, name: `Webhook ${n}`, url: `https://example.com/hook-${n}`,
  events: ['pad.created'], active: true, consecutive_failures: 0, last_status: null,
}));
const response = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body } as Response);

async function setup() {
  const fetchMock = vi.fn().mockResolvedValueOnce(response({ webhooks: hooks, events: [] }));
  vi.stubGlobal('fetch', fetchMock);
  const { container } = render(<Webhooks />);
  await screen.findByText('Webhook 1');
  const rows = Array.from(container.querySelectorAll<HTMLElement>('.webhooks__item'));
  expect(rows).toHaveLength(4);
  return { container, rows, fetchMock };
}

afterEach(() => vi.unstubAllGlobals());

describe('Webhooks keyboard navigation (#33)', () => {
  it('arrows walk the webhook rows, Home/End jump to the ends, focus only', async () => {
    const { rows, fetchMock } = await setup();
    expect(rows.every(row => row.tabIndex === -1)).toBe(true);

    const deleteBtn = screen.getByRole('button', { name: 'webhooks.delete:Webhook 2' });
    deleteBtn.focus();
    fireEvent.keyDown(deleteBtn, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[2]);
    fireEvent.keyDown(rows[2]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(rows[1]);
    fireEvent.keyDown(rows[1]!, { key: 'End' });
    expect(document.activeElement).toBe(rows.at(-1));
    fireEvent.keyDown(rows.at(-1)!, { key: 'Home' });
    expect(document.activeElement).toBe(rows[0]);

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

  it('delete confirmation keeps focus on the row, cancel returns it there', async () => {
    const { rows } = await setup();
    rows[1]!.focus();
    fireEvent.click(screen.getByRole('button', { name: 'webhooks.delete:Webhook 2' }));
    expect(await screen.findByRole('button', { name: 'webhooks.confirmDelete:Webhook 2' })).toBeInTheDocument();
    await waitFor(() => expect(document.activeElement).toBe(rows[1]));
    fireEvent.click(screen.getByRole('button', { name: 'sidebar.bulkCancel' }));
    await waitFor(() => expect(document.activeElement).toBe(rows[1]));
  });

  it('focus lands on the next row after deleting a webhook', async () => {
    const { container, rows, fetchMock } = await setup();
    fetchMock.mockResolvedValueOnce(response({ deleted: true }));
    rows[1]!.focus();
    fireEvent.click(screen.getByRole('button', { name: 'webhooks.delete:Webhook 2' }));
    fireEvent.click(await screen.findByRole('button', { name: 'webhooks.confirmDelete:Webhook 2' }));
    await waitFor(() => expect(screen.queryByText('Webhook 2')).toBeNull());
    const remaining = Array.from(container.querySelectorAll<HTMLElement>('.webhooks__item'));
    expect(remaining).toHaveLength(3);
    await waitFor(() => expect(document.activeElement).toBe(remaining[1]));
    expect(remaining[1]).toHaveTextContent('Webhook 3');
  });

  it('focus lands on the previous row after deleting the last webhook', async () => {
    const { container, rows, fetchMock } = await setup();
    fetchMock.mockResolvedValueOnce(response({ deleted: true }));
    rows.at(-1)!.focus();
    fireEvent.click(screen.getByRole('button', { name: 'webhooks.delete:Webhook 4' }));
    fireEvent.click(await screen.findByRole('button', { name: 'webhooks.confirmDelete:Webhook 4' }));
    await waitFor(() => expect(screen.queryByText('Webhook 4')).toBeNull());
    const remaining = Array.from(container.querySelectorAll<HTMLElement>('.webhooks__item'));
    await waitFor(() => expect(document.activeElement).toBe(remaining.at(-1)));
    expect(remaining.at(-1)).toHaveTextContent('Webhook 3');
  });
});
