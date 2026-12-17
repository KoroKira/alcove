import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import QuickCapture from './QuickCapture';
import { api, ApiError } from '../api/client';

vi.mock('../api/client', () => {
  class MockApiError extends Error {
    status: number;
    constructor(message: string, status: number) {
      super(message);
      this.name = 'ApiError';
      this.status = status;
    }
  }
  return {
    ApiError: MockApiError,
    api: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
  };
});

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const put = vi.mocked(api.put);

function renderCapture(scratchPadId: string | null) {
  const onClose = vi.fn();
  const onScratchEnsured = vi.fn();
  render(
    <QuickCapture
      scratchPadId={scratchPadId}
      onClose={onClose}
      onScratchEnsured={onScratchEnsured}
    />,
  );
  const textarea = screen.getByLabelText('quickCapture.placeholder');
  const saveButton = screen.getByRole('button', { name: 'common.save' });
  return { onClose, onScratchEnsured, textarea, saveButton };
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe('QuickCapture', () => {
  it('creates the scratch pad via POST when none is known, then appends with CAS', async () => {
    post.mockResolvedValue({ id: 'scratch-1' });
    get.mockResolvedValue({
      content: 'déjà là', format: 'markdown', updated_at: '2026-12-17T10:00:00Z',
    });
    put.mockResolvedValue({ ok: true });

    const { onScratchEnsured, textarea, saveButton } = renderCapture(null);
    // The save button must not be dead just because no scratch tab
    // is known yet (the Keycloak-account bug).
    expect(saveButton).not.toBeDisabled();
    expect(screen.getByText('quickCapture.willCreateScratch')).toBeInTheDocument();

    fireEvent.change(textarea, { target: { value: 'nouvelle note' } });
    fireEvent.click(saveButton);

    await waitFor(() => expect(put).toHaveBeenCalledOnce());
    expect(post).toHaveBeenCalledWith('/api/pad/scratch');
    expect(onScratchEnsured).toHaveBeenCalledWith('scratch-1');
    expect(get).toHaveBeenCalledWith('/api/pad/scratch-1');
    const [url, options] = put.mock.calls[0] as [string, { body: Record<string, string> }];
    expect(url).toBe('/api/pad/scratch-1/doc');
    // Existing content is preserved and the append is CAS-guarded.
    expect(options.body.content).toContain('déjà là');
    expect(options.body.content).toContain('nouvelle note');
    expect(options.body.expected_updated_at).toBe('2026-12-17T10:00:00Z');
  });

  it('appends to the known scratch without POSTing', async () => {
    get.mockResolvedValue({ content: '', format: 'markdown', updated_at: 't0' });
    put.mockResolvedValue({ ok: true });

    const { textarea, saveButton } = renderCapture('scratch-9');
    fireEvent.change(textarea, { target: { value: 'hello' } });
    fireEvent.click(saveButton);

    await waitFor(() => expect(put).toHaveBeenCalledOnce());
    expect(post).not.toHaveBeenCalled();
    expect(put.mock.calls[0]?.[0]).toBe('/api/pad/scratch-9/doc');
  });

  it('refetches and re-appends after a 409 instead of clobbering', async () => {
    get
      .mockResolvedValueOnce({ content: 'v1', format: 'markdown', updated_at: 't1' })
      .mockResolvedValueOnce({
        content: 'v1\n\nnote concurrente', format: 'markdown', updated_at: 't2',
      });
    put
      .mockRejectedValueOnce(new ApiError('stale', 409))
      .mockResolvedValueOnce({ ok: true });

    const { textarea, saveButton } = renderCapture('scratch-9');
    fireEvent.change(textarea, { target: { value: 'ma note' } });
    fireEvent.click(saveButton);

    await waitFor(() => expect(put).toHaveBeenCalledTimes(2));
    const second = put.mock.calls[1] as [string, { body: Record<string, string> }];
    expect(second[1].body.content).toContain('note concurrente');
    expect(second[1].body.content).toContain('ma note');
    expect(second[1].body.expected_updated_at).toBe('t2');
  });

  it('keeps the text and shows an honest error when saving fails', async () => {
    post.mockRejectedValue(new ApiError('boom', 500));

    const { onClose, textarea, saveButton } = renderCapture(null);
    fireEvent.change(textarea, { target: { value: 'ne pas perdre ça' } });
    fireEvent.click(saveButton);

    expect(await screen.findByRole('alert')).toHaveTextContent('quickCapture.saveFailed');
    expect(textarea).toHaveValue('ne pas perdre ça');
    expect(saveButton).not.toBeDisabled();
    expect(onClose).not.toHaveBeenCalled();
    expect(put).not.toHaveBeenCalled();
  });

  it('retries against the resolved scratch after an append failure', async () => {
    post.mockResolvedValue({ id: 'scratch-1' });
    get.mockResolvedValue({ content: '', format: 'markdown', updated_at: 't0' });
    put
      .mockRejectedValueOnce(new ApiError('boom', 500))
      .mockResolvedValueOnce({ ok: true });

    const { textarea, saveButton } = renderCapture(null);
    fireEvent.change(textarea, { target: { value: 'retry me' } });
    fireEvent.click(saveButton);
    expect(await screen.findByRole('alert')).toBeInTheDocument();

    fireEvent.click(saveButton);
    await waitFor(() => expect(put).toHaveBeenCalledTimes(2));
    // The pad was already created: no second ensure POST.
    expect(post).toHaveBeenCalledOnce();
  });
});
