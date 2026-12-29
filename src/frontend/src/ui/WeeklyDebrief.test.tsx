import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { api } from '../api/client';
import WeeklyDebrief from './WeeklyDebrief';

vi.mock('../api/client', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

it('loads on demand, links the citation and clears it on opt-out without regenerating', async () => {
  const select = vi.fn();
  const source = { pad: 'pad', title: 'Cours', excerpt: 'Prix: 5' };
  vi.mocked(api.get).mockResolvedValueOnce({ enabled: false }).mockResolvedValueOnce({
    enabled: true, items: [source], cards: [], conflicts: [],
  });
  render(<WeeklyDebrief onSelectPad={select} />);
  expect(api.get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText(/weekly.title/));
  fireEvent.click(await screen.findByText('weekly.enable'));
  fireEvent.click(await screen.findByText('Cours'));
  expect(select).toHaveBeenCalledWith('pad');
  expect(screen.getByText('Prix: 5')).toBeTruthy();
  fireEvent.click(screen.getByText('weekly.disable'));
  expect(await screen.findByText('weekly.enable')).toBeTruthy();
  expect(screen.queryByText('Cours')).toBeNull();
  expect(api.post).toHaveBeenLastCalledWith('/api/review/weekly', { body: { enabled: false } });
  expect(api.get).toHaveBeenCalledTimes(2);
});
