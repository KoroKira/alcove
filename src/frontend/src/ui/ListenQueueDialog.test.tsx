import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import ListenButton from './ListenButton';
import ListenQueueDialog from './ListenQueueDialog';

vi.mock('../api/client', () => ({ api: { post: vi.fn() } }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'fr' } }),
}));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
});

it('opens from the document, adds both sources, reorders and removes them', async () => {
  vi.stubGlobal('speechSynthesis', {});
  const padId = '12345678-1234-1234-1234-123456789012';
  vi.mocked(api.post).mockResolvedValueOnce({ [padId]: { title: 'Dummy', summary: true } });
  render(<>
    <ListenButton lang="fr" padId={padId} getText={() => ''} />
    <ListenQueueDialog user="dummy" />
  </>);
  const dialog = document.querySelector('dialog')!;
  dialog.showModal = () => { dialog.open = true; };
  fireEvent.click(screen.getByRole('button', { name: 'listenQueue.title' }));
  expect(screen.getByText('listenQueue.empty')).toBeTruthy();
  fireEvent.click(await screen.findByText('+ listenQueue.document'));
  fireEvent.click(screen.getByText('+ listenQueue.summary'));
  fireEvent.click(screen.getAllByLabelText('listenQueue.up')[1]!);
  expect(screen.getAllByRole('listitem')[0]?.textContent).toContain('listenQueue.summary');
  fireEvent.click(screen.getAllByLabelText('listenQueue.remove')[0]!);
  fireEvent.click(screen.getByLabelText('listenQueue.remove'));
  expect(screen.getByText('listenQueue.empty')).toBeTruthy();
});
