import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { api } from '../api/client';
import StructuredImport from './StructuredImport';

vi.mock('../api/client', () => ({ api: { post: vi.fn() }, ApiError: class ApiError extends Error {} }));
vi.mock('../lib/workspaceScope', () => ({ getWorkspaceScope: () => 'team' }));

it('previews a DOCX before writing, then creates it only after confirmation', async () => {
  const onImported = vi.fn();
  const file = new File(['docx bytes'], 'rapport.docx');
  const stats = { headings: 1, tables: 0, images_mapped: 0, images_unmapped: 0, links_mapped: 0, links_unmapped: 0 };
  vi.mocked(api.post)
    .mockResolvedValueOnce({ dry_run: true, title: 'Rapport', status: 'would_create', warnings: [], stats })
    .mockResolvedValueOnce({ dry_run: false, title: 'Rapport', status: 'created', id: 'pad-1', warnings: [], stats });

  const { container } = render(<StructuredImport kind="docx" onImported={onImported} onClose={vi.fn()} />);
  await act(async () => { fireEvent.change(container.querySelector('input')!, { target: { files: [file] } }); });

  expect(api.post).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledWith(
    '/api/pad/import/docx?dry_run=true&workspace_id=team&filename=rapport.docx',
    { body: file },
  );
  expect(screen.getByText('Rapport')).toBeInTheDocument();
  expect(onImported).not.toHaveBeenCalled();

  const confirm = screen.getByText(/structuredImport.confirm/);
  await act(async () => { fireEvent.click(confirm); });

  expect(onImported).toHaveBeenCalledWith(['pad-1']);
  expect(api.post).toHaveBeenLastCalledWith(
    '/api/pad/import/docx?dry_run=false&workspace_id=team&filename=rapport.docx',
    { body: file },
  );
});

it('lists every Confluence page from the dry-run report, including a skipped one, before import', async () => {
  const onImported = vi.fn();
  const file = new File(['zip bytes'], 'export.zip');
  const page = { name: 'Page Alpha', status: 'would_create', warnings: [], stats: {
    headings: 1, tables: 0, images_mapped: 0, images_unmapped: 0, links_mapped: 0, links_unmapped: 0,
  } };
  vi.mocked(api.post)
    .mockResolvedValueOnce({
      dry_run: true,
      items: [page, { name: 'index.html', status: 'skipped', reason: 'Sommaire Confluence ignoré' }],
      warnings: [],
    })
    .mockResolvedValueOnce({
      dry_run: false,
      items: [{ ...page, status: 'created', id: 'pad-2' }, { name: 'index.html', status: 'skipped', reason: 'Sommaire Confluence ignoré' }],
      warnings: [],
    });

  const { container } = render(<StructuredImport kind="confluence" onImported={onImported} onClose={vi.fn()} />);
  await act(async () => { fireEvent.change(container.querySelector('input')!, { target: { files: [file] } }); });

  expect(screen.getByText('Page Alpha')).toBeInTheDocument();
  expect(screen.getByText('index.html')).toBeInTheDocument();
  expect(screen.getByText('Sommaire Confluence ignoré')).toBeInTheDocument();

  const confirm = screen.getByText(/structuredImport.confirm/);
  await act(async () => { fireEvent.click(confirm); });
  expect(onImported).toHaveBeenCalledWith(['pad-2']);
});
