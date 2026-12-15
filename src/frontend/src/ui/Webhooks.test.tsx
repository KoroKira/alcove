import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import Webhooks from './Webhooks';

const hook = {
  id: 'hook-1', name: 'n8n maison', url: 'https://hooks.example.com/alcove',
  events: ['pad.created'], active: true, consecutive_failures: 0, last_status: null,
};
const response = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body } as Response);

function setup(hooks: unknown[] = []) {
  const fetchMock = vi.fn().mockResolvedValueOnce(response({ webhooks: hooks, events: [] }));
  vi.stubGlobal('fetch', fetchMock);
  render(<Webhooks />);
  return fetchMock;
}
afterEach(() => vi.unstubAllGlobals());

describe('Webhooks', () => {
  it('creates a webhook with selected events and shows the secret once', async () => {
    const fetchMock = setup();
    fetchMock.mockResolvedValueOnce(response({ webhook: hook, secret: 'whsec_test' }, 201));
    fireEvent.change(await screen.findByLabelText('webhooks.nameLabel'), { target: { value: 'n8n maison' } });
    fireEvent.change(screen.getByLabelText('webhooks.urlLabel'), { target: { value: 'https://hooks.example.com/alcove' } });
    fireEvent.click(screen.getByRole('button', { name: 'webhooks.create' }));
    const secret = await screen.findByLabelText('webhooks.secretLabel');
    expect(secret).toHaveAttribute('type', 'password');
    expect(fetchMock).toHaveBeenLastCalledWith('/api/webhooks', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({
        name: 'n8n maison',
        url: 'https://hooks.example.com/alcove',
        events: ['pad.created', 'pad.updated'],
      }),
    }));
    fireEvent.click(screen.getByRole('button', { name: 'webhooks.savedSecret' }));
    expect(screen.queryByDisplayValue('whsec_test')).not.toBeInTheDocument();
  });

  it('requires confirmation before deleting and can send a test', async () => {
    const fetchMock = setup([hook]);
    fetchMock.mockResolvedValueOnce(response({
      delivery: {
        id: 'd1', event: 'webhook.test', status: 'success', attempts: 1,
        response_status: 204, error: null, created_at: '2026-12-15T16:30:00Z',
      },
    }));
    fireEvent.click(await screen.findByRole('button', { name: 'webhooks.sendTest:n8n maison' }));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('webhooks.testSucceeded'));
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/webhooks/hook-1/test',
      expect.objectContaining({ method: 'POST' }),
    );

    fireEvent.click(screen.getByRole('button', { name: 'webhooks.delete:n8n maison' }));
    expect(fetchMock).toHaveBeenCalledTimes(2);
    fetchMock.mockResolvedValueOnce(response({ deleted: true }));
    fireEvent.click(screen.getByRole('button', { name: 'webhooks.confirmDelete:n8n maison' }));
    await waitFor(() => expect(screen.getByText('webhooks.none')).toBeInTheDocument());
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/webhooks/hook-1',
      expect.objectContaining({ method: 'DELETE' }),
    );
  });

  it('reports a load failure without pretending there are no webhooks', async () => {
    const fetchMock = vi.fn().mockResolvedValue(response({ detail: 'Reconnectez-vous à Alcove.' }, 401));
    vi.stubGlobal('fetch', fetchMock);
    render(<Webhooks />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Reconnectez-vous à Alcove.');
    expect(screen.queryByText('webhooks.none')).not.toBeInTheDocument();
  });
});
