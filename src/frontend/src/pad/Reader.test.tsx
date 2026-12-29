import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { anchorAt, Reader, restore } from './Reader';
import { apiFetch } from '../api/client';

vi.mock('../api/client', () => ({ apiFetch: vi.fn() }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

function viewport(heights: number[]) {
  const el = document.createElement('div');
  heights.forEach((height, index) => {
    const child = document.createElement('p');
    child.getBoundingClientRect = () => {
      const top = heights.slice(0, index).reduce((a, b) => a + b, 0) - el.scrollTop;
      return { top, bottom: top + height, height } as DOMRect;
    };
    el.append(child);
  });
  return el;
}

it('restores the same paragraph and fraction after mobile reflow', () => {
  const wide = viewport([100, 200, 300]);
  wide.scrollTop = 150;
  const bookmark = anchorAt(wide);
  expect(bookmark).toEqual({ block: 1, fraction: .25 });
  const narrow = viewport([240, 600, 800]);
  restore(narrow, bookmark);
  expect(narrow.scrollTop).toBe(390);
  expect(anchorAt(narrow)).toEqual(bookmark);
});

it('loads server progress, coalesces scroll and font changes, flushes on close', async () => {
  const current = viewport([240, 600, 800]);
  vi.mocked(apiFetch).mockResolvedValue(new Response(JSON.stringify({ block: 1, fraction: .25, size: 20 })));
  const view = render(<Reader padId="dummy" preview={{ current }} hasBooks={false} />);
  await waitFor(() => expect(current.scrollTop).toBe(390));
  current.scrollTop = 540;
  fireEvent.scroll(current);
  fireEvent.scroll(current);
  fireEvent.click(screen.getByLabelText('reader.larger'));
  expect(current.style.fontSize).toBe('22px');
  expect(apiFetch).toHaveBeenCalledTimes(1);
  view.unmount();
  await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(2));
  expect(JSON.parse(String(vi.mocked(apiFetch).mock.calls[1]![1]?.body)))
    .toEqual({ block: 1, fraction: .5, book: '', size: 22 });
});

it('opens an EPUB as inert text, resets and returns to the pad', async () => {
  const current = viewport([100, 200]);
  const key = 'a'.repeat(64);
  vi.mocked(apiFetch).mockReset().mockImplementation(async (url, options) => {
    if (options?.method === 'PUT') return new Response('{}');
    if (url.endsWith('/epub')) return new Response(JSON.stringify([{ key, name: 'dummy.epub' }]));
    if (url.includes('?book=')) return new Response(JSON.stringify([
      { section: '1 · Voyage', text: '<img src="dummy"> Zanzibar' },
    ]));
    return new Response(JSON.stringify({ block: 0, fraction: 0, book: '', size: 16 }));
  });
  const view = render(<Reader padId="dummy" preview={{ current }} hasBooks />);
  const select = await screen.findByRole('combobox');
  fireEvent.change(select, { target: { value: key } });
  expect(await screen.findByText('1 · Voyage')).toBeInTheDocument();
  expect(current.style.display).toBe('none');
  expect(screen.getByText(/Zanzibar/).querySelector('img')).toBeNull();
  fireEvent.click(screen.getByText('reader.reset'));
  expect(apiFetch).toHaveBeenCalledWith('/api/pad/dummy/reader', expect.objectContaining({
    method: 'PUT', body: JSON.stringify({ block: 0, fraction: 0, book: key }),
  }));
  fireEvent.change(select, { target: { value: '' } });
  expect(current.style.display).toBe('');
  expect(screen.queryByText(/Zanzibar/)).toBeNull();
  view.unmount();
});
