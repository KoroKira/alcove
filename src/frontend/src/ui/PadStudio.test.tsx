import { fireEvent, render, screen, cleanup, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { apiFetch } from '../api/client';
import { downloadText } from '../lib/exportUtils';
import PadStudio from './PadStudio';

vi.mock('../api/client', () => ({ apiFetch: vi.fn() }));
vi.mock('../lib/exportUtils', () => ({ downloadText: vi.fn(), escapeHtmlText: (x: string) => x }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (s: string) => s, i18n: { language: 'fr' } }) }));
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.unstubAllGlobals(); });

function open() {
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  render(<PadStudio padId="dummy" />);
  fireEvent.click(screen.getByText('studio.title', { selector: 'button' }));
}
const ok = () => Response.json({ id: 'dummy', title: 'Secret', content: 'Test dummy' });
it('stranger cannot generate or download', async () => {
  vi.mocked(apiFetch).mockResolvedValueOnce(new Response(null, { status: 403 }));
  open();
  await screen.findByText('studio.error');
  expect(screen.queryByText(/TXT/)).toBeNull();
  expect(downloadText).not.toHaveBeenCalled();
});
it.each(['script','info','slides'])('checks access again before exporting %s', async kind => {
  vi.mocked(apiFetch).mockResolvedValueOnce(ok()).mockResolvedValueOnce(new Response(null, { status: 403 }));
  open();
  fireEvent.click(await screen.findByText(new RegExp('studio.' + kind)));
  await screen.findByText('studio.error');
  expect(screen.queryByText(/Test dummy/)).toBeNull();
  expect(downloadText).not.toHaveBeenCalled();
});
it('never sends speech to a remote voice', async () => {
  const speak = vi.fn();
  vi.stubGlobal('speechSynthesis', { speak, getVoices: () => [{ lang: 'fr', localService: false }] });
  vi.mocked(apiFetch).mockResolvedValueOnce(ok()).mockResolvedValueOnce(ok());
  open();
  fireEvent.click(await screen.findByText('studio.play'));
  await screen.findByText('studio.noVoice');
  expect(speak).not.toHaveBeenCalled();
});
it.each(['script','info','slides'])('downloads %s from an unchanged authorized source', async kind => {
  vi.mocked(apiFetch).mockResolvedValueOnce(ok()).mockResolvedValueOnce(ok());
  open();
  fireEvent.click(await screen.findByText(new RegExp('studio.' + kind)));
  await waitFor(() => expect(downloadText).toHaveBeenCalledTimes(1));
  expect(vi.mocked(downloadText).mock.calls[0]![0]).toContain('Test dummy');
});
