import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { api } from '../api/client';
import Consolidation from './Consolidation';

vi.mock('../api/client', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

it('previews both notes, allows cancellation and confirms only the reviewed revision', async () => {
  const pair = { a: 'a', b: 'b', titles: ['A', 'B'], same: true };
  vi.mocked(api.get).mockResolvedValue({ items: [pair], journal: [] });
  vi.mocked(api.post).mockResolvedValue({
    titles: pair.titles, before: 'first', other: 'second', after: 'combined',
    revision: 'v1', archive: true, conflict: true,
  });
  render(<Consolidation />);
  fireEvent.click(await screen.findByText('consolidation.merge'));
  expect(await screen.findByText('combined')).toBeTruthy();
  expect(screen.getByRole('alert').textContent).toBe('consolidation.conflict');
  expect(api.post).toHaveBeenCalledWith('/api/pad/consolidation', {
    body: { a: 'a', b: 'b', action: 'merge' },
  });
  fireEvent.click(screen.getByText('consolidation.cancel'));
  expect(api.post).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText('consolidation.merge'));
  fireEvent.click(await screen.findByText('consolidation.confirm'));
  await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
  expect(api.post).toHaveBeenLastCalledWith('/api/pad/consolidation', {
    body: { a: 'a', b: 'b', action: 'merge', confirm: true, revision: 'v1' },
  });
});
