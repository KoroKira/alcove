import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { apiFetch } from '../api/client';
import { BannerMenu } from './BannerMenu';

vi.mock('../api/client', () => ({ apiFetch: vi.fn() }));

it('validates uploads and applies only successful responses', async () => {
  const change = vi.fn();
  const result = { kind: 'custom', url: '/saved', can_edit: true };
  const request = vi.mocked(apiFetch);
  request.mockResolvedValueOnce(Response.json(result))
    .mockResolvedValueOnce(new Response(null, { status: 403 }))
    .mockResolvedValueOnce(Response.json({ kind: 'auto', can_edit: true }));
  render(<BannerMenu id="abc" title="Notes" banner={{ kind: 'auto', can_edit: true }}
    x={0} y={0} onChange={change} onClose={vi.fn()} />);
  const input = document.querySelector('input[type=file]')!;
  for (const file of [
    new File(['abc'], 'bad.txt', { type: 'text/plain' }),
    new File([new Uint8Array(4194305)], 'big.png', { type: 'image/png' }),
  ]) {
    fireEvent.change(input, { target: { files: [file] } });
    expect(screen.getByRole('alert')).toHaveTextContent('banner.invalid');
    expect(request).not.toHaveBeenCalled();
  }
  const image = new File(['abc'], 'ok.png', { type: 'image/png' });
  fireEvent.change(input, { target: { files: [image] } });
  await waitFor(() => expect(change).toHaveBeenCalledWith(result));
  expect(request).toHaveBeenCalledWith('/api/pad/abc/banner/image', { method: 'PUT', body: expect.any(FormData) });
  expect((request.mock.calls[0]![1]!.body as FormData).get('file')).toBe(image);
  fireEvent.click(screen.getByText('banner.shuffle'));
  expect(await screen.findByRole('alert')).toHaveTextContent('banner.error');
  expect(JSON.parse(String(request.mock.calls[1]![1]!.body))).toEqual({ mode: 'generated', shuffle: true });
  expect(change).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByText('banner.auto'));
  await waitFor(() => expect(change).toHaveBeenCalledWith({ kind: 'auto', can_edit: true }));
  expect(request).toHaveBeenLastCalledWith('/api/pad/abc/banner', { method: 'DELETE' });
});

it('shows eight generated patterns even when the current banner is an image', () => {
  render(<BannerMenu id="abc" title="Notes" banner={{ kind: 'custom', url: '/cover.jpg', can_edit: true }}
    x={0} y={0} onClose={vi.fn()} />);
  expect(screen.getByRole('menu', { name: 'banner.edit — Notes' })).toBeInTheDocument();
  const grid = screen.getByRole('group', { name: 'banner.motifGroup' });
  expect(grid.querySelectorAll('svg')).toHaveLength(8);
  expect(grid.querySelector('img')).toBeNull();
  expect(screen.getByRole('group', { name: 'banner.paletteGroup' })).toBeInTheDocument();
});

it('chooses the no-image fallback locally, text by default', () => {
  localStorage.removeItem('alcove-card-fallback');
  render(<BannerMenu id="abc" title="Notes" banner={{ kind: 'auto', can_edit: true }}
    x={0} y={0} onClose={vi.fn()} />);
  expect(screen.getByText('banner.fallbackText')).toHaveAttribute('aria-checked', 'true');
  fireEvent.click(screen.getByText('banner.fallbackGenerated'));
  expect(screen.getByText('banner.fallbackGenerated')).toHaveAttribute('aria-checked', 'true');
  expect(localStorage.getItem('alcove-card-fallback')).toBe('generated');
  localStorage.removeItem('alcove-card-fallback');
});
