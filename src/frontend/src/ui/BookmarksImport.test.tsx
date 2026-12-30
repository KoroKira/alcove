import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { api } from '../api/client';
import BookmarksImport from './BookmarksImport';

vi.mock('../api/client', () => ({ api: { post: vi.fn() } }));
vi.mock('../lib/workspaceScope', () => ({ getWorkspaceScope: () => 'team' }));

it('previews CSV without web ingestion and sends the same file only after confirmation', async () => {
  const onImported = vi.fn();
  const file = new File(['url\nhttps://example.test'], 'bookmarks.csv');
  const item = { row: 2, title: 'Example' };
  vi.mocked(api.post)
    .mockResolvedValueOnce({ items: [{ ...item, status: 'would_create' }] })
    .mockResolvedValueOnce({ items: [{ ...item, status: 'created', id: 'pad' }] });
  const { container } = render(<BookmarksImport onImported={onImported} onClose={vi.fn()} />);
  await act(async () => { fireEvent.change(container.querySelector('input')!, { target: { files: [file] } }); });
  const confirm = screen.getByText(/bookmarks.confirmCsv/);
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledWith('/api/pad/import/bookmarks-csv?dry_run=true&workspace_id=team', { body: file });
  expect(onImported).not.toHaveBeenCalled();
  await act(async () => { fireEvent.click(confirm); });
  expect(onImported).toHaveBeenCalledWith(['pad']);
  expect(api.post).toHaveBeenLastCalledWith('/api/pad/import/bookmarks-csv?dry_run=false&workspace_id=team', { body: file });
});
