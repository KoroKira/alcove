import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { api } from '../api/client';
import LibraryHealthSummary, { type HealthSummary } from './LibraryHealthSummary';

vi.mock('../api/client', () => ({ api: { get: vi.fn() } }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

const summary: HealthSummary = {
  limit: 20, pads: 6, folders: 2, unfiled: 2, untagged: 2,
  duplicate_tags: { groups_total: 1, truncated: false, groups: [{ key: 'icam', pad_count: 4, tags: [{ tag: 'ICAM', count: 2 }, { tag: 'Icam', count: 2 }] }] },
  duplicate_titles: { groups: [{ title: 'dummy a', count: 2 }], truncated: false },
  expired_verifications: { total: 1, truncated: false, items: [{ pad_id: 'p1', title: 'Périmé', expired_at: null }] },
  top_folders: { items: [{ folder: 'Projets', count: 2 }], truncated: true },
};

it('shows the exact counters, duplicate tag spellings and a truncation note, read-only', async () => {
  vi.mocked(api.get).mockResolvedValue(summary);
  const onSelectPad = vi.fn();
  render(<LibraryHealthSummary onSelectPad={onSelectPad} />);
  expect(screen.getByText('libraryHealth.healthLoading')).toBeTruthy();
  expect(await screen.findByText('ICAM · 2')).toBeTruthy();
  expect(screen.getByText('Icam · 2')).toBeTruthy();
  expect(screen.getByText('6')).toBeTruthy();
  expect(screen.getByText('Projets')).toBeTruthy();
  expect(screen.getByText('libraryHealth.healthMore')).toBeTruthy();
  fireEvent.click(screen.getByText('Périmé'));
  expect(onSelectPad).toHaveBeenCalledWith('p1');
  expect(api.get).toHaveBeenCalledWith('/api/pad/library-health');
});

it('shows zeros and no empty sections for an empty library', async () => {
  vi.mocked(api.get).mockResolvedValue({
    ...summary, pads: 0, folders: 0, unfiled: 0, untagged: 0,
    duplicate_tags: { groups_total: 0, groups: [], truncated: false },
    duplicate_titles: { groups: [], truncated: false },
    expired_verifications: { total: 0, items: [], truncated: false },
    top_folders: { items: [], truncated: false },
  });
  render(<LibraryHealthSummary />);
  await waitFor(() => expect(screen.getAllByText('0').length).toBe(5));
  expect(screen.queryByText('libraryHealth.healthTopFolders')).toBeNull();
});

it('shows a clear error when the summary cannot load', async () => {
  vi.mocked(api.get).mockRejectedValue(new Error('boom'));
  render(<LibraryHealthSummary />);
  expect((await screen.findByRole('alert')).textContent).toBe('libraryHealth.healthError');
});
