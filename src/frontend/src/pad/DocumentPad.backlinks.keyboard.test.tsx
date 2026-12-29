import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import DocumentPad from './DocumentPad';

vi.mock('@monaco-editor/react', () => ({
  loader: { config: vi.fn() },
  default: ({ value, onChange, options }: { value: string; onChange: (value: string) => void; options: { readOnly?: boolean; ariaLabel?: string } }) => (
    <textarea aria-label={options.ariaLabel} value={value} readOnly={options.readOnly} onChange={event => onChange(event.target.value)} />
  ),
}));
vi.mock('monaco-editor/esm/vs/editor/editor.api', () => ({}));
vi.mock('monaco-editor/esm/vs/basic-languages/monaco.contribution', () => ({}));
vi.mock('monaco-vim', () => ({ initVimMode: vi.fn() }));
vi.mock('mermaid', () => ({ default: { initialize: vi.fn(), run: vi.fn() } }));
vi.mock('../lib/slashCommands', () => ({ registerSlashCommands: vi.fn() }));
vi.mock('../hooks/useRelatedPads', () => ({ useRelatedPads: () => ({ related: [], notIndexed: false }) }));
vi.mock('../ui/ListenButton', () => ({ default: () => null }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string, opts?: { count?: unknown }) => key === "editor.backlinks" ? String(opts?.count) : key, i18n: { language: 'fr' } }) }));

const backlinks = [
  { id: 'pad-a', display_name: 'Alpha', pad_type: 'document' },
  { id: 'pad-b', display_name: 'Bravo', pad_type: 'document' },
  { id: 'pad-c', display_name: 'Charlie', pad_type: 'canvas' },
  { id: 'pad-d', display_name: 'Delta', pad_type: 'document' },
];

function response(body: unknown): Response {
  return { ok: true, status: 200, json: async () => body } as Response;
}

async function renderPad() {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.includes('/backlinks?limit=100')) return response({ backlinks });
    return response({ content: 'Linked document', updated_at: 'version-1' });
  }));
  const onSelectPad = vi.fn();
  const { container } = render(<DocumentPad padId="target-pad" onSelectPad={onSelectPad} />);
  await screen.findByRole('button', { name: 'Delta' }, { timeout: 5000 });
  const items = Array.from(
    container.querySelectorAll<HTMLButtonElement>('.document-pad__backlinks-list .document-pad__backlink-item'),
  );
  expect(items).toHaveLength(4);
  return { items, onSelectPad };
}

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); localStorage.clear(); });

describe('DocumentPad backlinks keyboard navigation (#33)', () => {
  it('the list is a single Tab stop that follows the last focused backlink', async () => {
    const user = userEvent.setup();
    const { items } = await renderPad();

    expect(items.map(item => item.tabIndex)).toEqual([0, -1, -1, -1]);

    // Tab from the list's only stop leaves the list, it never walks it.
    items[0]!.focus();
    await user.tab();
    expect(items).not.toContain(document.activeElement);
    await user.tab({ shift: true });
    expect(document.activeElement).toBe(items[0]);

    // Arrowing moves the Tab stop with focus.
    fireEvent.keyDown(items[0]!, { key: 'ArrowDown' });
    fireEvent.keyDown(items[1]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(items[2]);
    expect(items.map(item => item.tabIndex)).toEqual([-1, -1, 0, -1]);
    await user.tab();
    expect(items).not.toContain(document.activeElement);
    await user.tab({ shift: true });
    expect(document.activeElement).toBe(items[2]);
  });

  it('arrows walk the backlinks, Home/End jump to the ends, no wrap-around', async () => {
    const { items, onSelectPad } = await renderPad();

    items[0]!.focus();
    fireEvent.keyDown(items[0]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(items[0]);
    fireEvent.keyDown(items[0]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(items[1]);
    fireEvent.keyDown(items[1]!, { key: 'End' });
    expect(document.activeElement).toBe(items[3]);
    fireEvent.keyDown(items[3]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(items[3]);
    fireEvent.keyDown(items[3]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(items[2]);
    fireEvent.keyDown(items[2]!, { key: 'Home' });
    expect(document.activeElement).toBe(items[0]);
    // Chips sit in rows: Left/Right walk them too.
    fireEvent.keyDown(items[0]!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(items[1]);
    fireEvent.keyDown(items[1]!, { key: 'ArrowLeft' });
    expect(document.activeElement).toBe(items[0]);

    // Navigation is focus only, it never opens a pad.
    expect(onSelectPad).not.toHaveBeenCalled();
  });

  it('modified arrows are left alone', async () => {
    const { items } = await renderPad();

    items[1]!.focus();
    for (const modifier of ['ctrlKey', 'metaKey', 'altKey'] as const) {
      expect(fireEvent.keyDown(items[1]!, { key: 'ArrowDown', [modifier]: true })).toBe(true);
      expect(document.activeElement).toBe(items[1]);
    }
    expect(fireEvent.keyDown(items[1]!, { key: 'End', ctrlKey: true })).toBe(true);
    expect(document.activeElement).toBe(items[1]);
  });

  it('Enter and Space open the focused backlink', async () => {
    const user = userEvent.setup();
    const { items, onSelectPad } = await renderPad();

    items[0]!.focus();
    fireEvent.keyDown(items[0]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(items[1]);
    await user.keyboard('{Enter}');
    expect(onSelectPad).toHaveBeenLastCalledWith('pad-b');

    fireEvent.keyDown(items[1]!, { key: 'End' });
    expect(document.activeElement).toBe(items[3]);
    await user.keyboard(' ');
    expect(onSelectPad).toHaveBeenLastCalledWith('pad-d');
    expect(onSelectPad).toHaveBeenCalledTimes(2);
  });
});

it('shows a lower bound until the last page and appends unique links', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.includes('cursor=abc')) return response({ backlinks, total: 4, has_more: false });
    if (url.includes('backlinks?limit=100')) return response({ backlinks: backlinks.slice(0, 2), total: null, has_more: true, next_cursor: 'abc' });
    return response({ content: 'Linked document' });
  }));
  render(<DocumentPad padId="target-pad" />);
  expect(await screen.findByText('2+')).toBeInTheDocument();
  fireEvent.click(screen.getByText('dashboard.moreItems'));
  expect(await screen.findByText('Delta')).toBeInTheDocument();
  expect(screen.getAllByText('Alpha')).toHaveLength(1);
  expect(screen.getByText('4')).toBeInTheDocument();
  expect(screen.queryByText('dashboard.moreItems')).toBeNull();
});
