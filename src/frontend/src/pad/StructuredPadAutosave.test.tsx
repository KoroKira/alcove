import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { writeStructuredPadDraft } from '../lib/structuredPadDraft';
import type { ComponentType } from 'react';
import DatabasePad, { type DatabaseData } from './DatabasePad';
import KanbanPad, { type KanbanData } from './KanbanPad';
import GanttPad, { type GanttData } from './GanttPad';

type StructuredPadData = DatabaseData | KanbanData | GanttData;
type StructuredPadComponent = ComponentType<{
  padId: string;
  data: StructuredPadData;
  onDataChange: (data: StructuredPadData) => void;
}>;

const firstPad = {
  columns: [{ id: 'name', name: 'Name' }],
  rows: [],
  updated_at: 'version-a',
};

const secondPad = {
  columns: [{ id: 'name', name: 'Name' }],
  rows: [{ id: 'row-b', cells: { name: 'Second pad row' } }],
  updated_at: 'version-b',
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe('DatabasePad autosave', () => {
  it('retries an unsaved database edit after network reconnection', async () => {
    let attempts = 0;
    const fetchMock = vi.fn(async () => {
      attempts += 1;
      if (attempts === 1) throw new Error('offline');
      return { ok: true, status: 200, json: async () => ({ updated_at: 'version-b' }) } as Response;
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<DatabasePad padId="offline-database" data={firstPad} onDataChange={vi.fn()} />);

    act(() => window.dispatchEvent(new Event('offline')));
    fireEvent.click(screen.getByRole('button', { name: 'database.newRow' }));
    await waitFor(() => expect(attempts).toBe(1), { timeout: 2000 });
    act(() => window.dispatchEvent(new Event('online')));

    await waitFor(() => expect(attempts).toBe(2), { timeout: 3000 });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('does not show an old pad save conflict after switching to another database pad', async () => {
    const pending = deferred<Response>();
    const fetchMock = vi.fn(() => pending.promise);
    vi.stubGlobal('fetch', fetchMock);
    const onDataChange = vi.fn();

    const { rerender } = render(
      <DatabasePad padId="pad-a" data={firstPad} onDataChange={onDataChange} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'database.newRow' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/pad/pad-a/data',
      expect.objectContaining({ method: 'PUT' }),
    ), { timeout: 1500 });

    rerender(<DatabasePad padId="pad-b" data={secondPad} onDataChange={onDataChange} />);
    expect(await screen.findByDisplayValue('Second pad row')).toBeInTheDocument();

    await act(async () => {
      pending.resolve({ ok: false, status: 409 } as Response);
      await pending.promise;
    });

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByDisplayValue('Second pad row')).toBeInTheDocument();
  });

  it('keeps the new pad recovery draft visible when an old save succeeds late', async () => {
    const pending = deferred<Response>();
    const fetchMock = vi.fn(() => pending.promise);
    vi.stubGlobal('fetch', fetchMock);
    const onDataChange = vi.fn();
    const recoveredData = {
      columns: [{ id: 'name', name: 'Name' }],
      rows: [{ id: 'recovered', cells: { name: 'Unsaved second-pad row' } }],
    };

    const { rerender } = render(
      <DatabasePad padId="pad-a" data={firstPad} onDataChange={onDataChange} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'database.newRow' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled(), { timeout: 1500 });

    writeStructuredPadDraft('pad-b', recoveredData, 'version-b');
    rerender(<DatabasePad padId="pad-b" data={secondPad} onDataChange={onDataChange} />);
    expect(await screen.findByText(/database\.draftRecovered/)).toBeInTheDocument();

    await act(async () => {
      pending.resolve({ ok: true, status: 200, json: async () => ({ updated_at: 'version-a2' }) } as Response);
      await pending.promise;
    });

    expect(screen.getByText(/database\.draftRecovered/)).toBeInTheDocument();
    expect(screen.getByDisplayValue('Unsaved second-pad row')).toBeInTheDocument();
  });

  it('does not show an old pad network failure on the newly selected pad', async () => {
    const pending = deferred<Response>();
    const fetchMock = vi.fn(() => pending.promise);
    vi.stubGlobal('fetch', fetchMock);
    const onDataChange = vi.fn();

    const { rerender } = render(
      <DatabasePad padId="pad-a" data={firstPad} onDataChange={onDataChange} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'database.newRow' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled(), { timeout: 1500 });
    rerender(<DatabasePad padId="pad-b" data={secondPad} onDataChange={onDataChange} />);

    await act(async () => {
      pending.reject(new Error('offline'));
      await pending.promise.catch(() => undefined);
    });

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});

describe('KanbanPad mobile card movement', () => {
  it('moves a card from its details without drag and saves the destination column', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => ({
      ok: true, status: 200, json: async () => ({ updated_at: 'version-b' }),
    }) as Response);
    vi.stubGlobal('fetch', fetchMock);
    render(
      <KanbanPad
        padId="kanban-mobile"
        data={{
          columns: [
            { id: 'todo', title: 'À faire', cards: [{ id: 'card-1', title: 'Préparer la démo' }] },
            { id: 'done', title: 'Terminé', cards: [] },
          ],
          updated_at: 'version-a',
        }}
        onDataChange={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'kanban.editCard:Préparer la démo' }));
    expect(screen.getByRole('dialog', { name: 'kanban.editCard:Préparer la démo' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'kanban.saveCard' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'kanban.colorLabel:kanban.colorViolet' })).toHaveAttribute('aria-pressed', 'false');
    const dialog = screen.getByRole('dialog', { name: 'kanban.editCard:Préparer la démo' });
    const lastAction = within(dialog).getByRole('button', { name: 'kanban.saveCard' });
    lastAction.focus();
    fireEvent.keyDown(lastAction, { key: 'Tab' });
    expect(dialog.querySelector('button')).toHaveFocus();
    fireEvent.change(screen.getByRole('combobox', { name: 'kanban.column' }), { target: { value: 'done' } });
    // The move is staged until Enregistrer, like every other edit.
    fireEvent.click(screen.getByRole('button', { name: 'kanban.saveCard' }));

    expect(screen.queryByRole('combobox', { name: 'kanban.column' })).not.toBeInTheDocument();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/pad/kanban-mobile/data',
      expect.objectContaining({ method: 'PUT' }),
    ), { timeout: 2000 });
    // KanbanPad also fires a relations GET on mount (#542): find the save
    // PUT by URL+method rather than assuming it is the first fetch call.
    const putCall = fetchMock.mock.calls.find(
      ([input, init]) => input === '/api/pad/kanban-mobile/data' && init?.method === 'PUT',
    )!;
    const saved = JSON.parse(putCall[1]!.body as string).data;
    expect(saved.columns[0].cards).toHaveLength(0);
    expect(saved.columns[1].cards).toEqual([{ id: 'card-1', title: 'Préparer la démo' }]);
  });
});

describe('GanttPad keyboard access', () => {
  it('opens task details with the keyboard and names the details panel', () => {
    render(
      <GanttPad
        padId="gantt-keyboard"
        data={{
          tasks: [{ id: 'task-1', name: 'Préparer la démo', start: '2026-10-24', end: '2026-10-25', progress: 0 }],
          updated_at: 'version-a',
        }}
        onDataChange={vi.fn()}
      />,
    );

    const task = screen.getByRole('button', { name: 'gantt.openTaskDetailsAria:Préparer la démo' });
    fireEvent.keyDown(task, { key: 'Enter' });

    expect(screen.getByRole('region', { name: 'gantt.detailRegionAria:Préparer la démo' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'gantt.closeDetails' })).toBeInTheDocument();
  });
});

describe.each([
  { name: 'database', Component: DatabasePad, data: firstPad, trigger: 'database.newRow' },
  { name: 'kanban', Component: KanbanPad, data: { columns: [{ id: 'todo', title: 'Todo', cards: [] }], fieldSchema: [], updated_at: 'version-a' }, trigger: 'kanban.addCardToColumn:Todo' },
  { name: 'gantt', Component: GanttPad, data: { tasks: [], fieldSchema: [], updated_at: 'version-a' }, trigger: 'gantt.task' },
])('$name metadata changes', ({ Component, data, trigger }) => {
  it('saves the edit after a metadata-only rename', async () => {
    const { updated_at: _version, ...serverData } = data;
    let writes = 0;
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === '/api/pad/metadata-pad' && init?.method !== 'PUT') {
        // Real API shape: body at the top level + updated_at + the
        // server-stamped schema_version (pad_content / stamp_schema_version).
        return { ok: true, status: 200, json: async () => ({ ...serverData, schema_version: 1, updated_at: 'version-b' }) } as Response;
      }
      if (url === '/api/pad/metadata-pad/data' && init?.method === 'PUT') {
        writes += 1;
        return writes === 1
          ? { ok: false, status: 409 } as Response
          : { ok: true, status: 200, json: async () => ({ updated_at: 'version-c' }) } as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    });
    vi.stubGlobal('fetch', fetchMock);
    const Pad = Component as unknown as StructuredPadComponent;
    render(<Pad padId="metadata-pad" data={data} onDataChange={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: new RegExp(`^${trigger}$`) }));
    if (trigger.startsWith('kanban.addCard')) {
      const title = screen.getByRole('textbox', { name: 'kanban.cardTitle' });
      fireEvent.change(title, { target: { value: 'Carte métadonnée' } });
      fireEvent.keyDown(title, { key: 'Enter' });
    }
    await waitFor(() => expect(writes).toBe(2), { timeout: 2000 });
    const attempts = fetchMock.mock.calls.filter(([url, init]) => url === '/api/pad/metadata-pad/data' && init?.method === 'PUT');
    expect(attempts.map(([, init]) => JSON.parse(String(init?.body)).expected_updated_at)).toEqual(['version-a', 'version-b']);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});

describe.each([
  {
    name: 'KanbanPad',
    url: '/api/pad/pad-a/data',
    first: { columns: [{ id: 'todo', title: 'Todo', cards: [] }], fieldSchema: [] },
    second: { columns: [{ id: 'doing', title: 'Second pad', cards: [] }], fieldSchema: [] },
    Component: KanbanPad,
    trigger: 'kanban.addCardToColumn:Todo',
  },
  {
    name: 'GanttPad',
    url: '/api/pad/pad-a/data',
    first: { tasks: [], fieldSchema: [] },
    second: { tasks: [], fieldSchema: [] },
    Component: GanttPad,
    trigger: 'gantt.task',
  },
])('$name autosave', ({ name, url, first, second, Component, trigger }) => {
  it('ignores a stale save conflict after switching to another pad', async () => {
    const pending = deferred<Response>();
    const fetchMock = vi.fn(() => pending.promise);
    vi.stubGlobal('fetch', fetchMock);
    const onDataChange = vi.fn();
    const Pad = Component as unknown as StructuredPadComponent;

    const { rerender } = render(<Pad padId="pad-a" data={first} onDataChange={onDataChange} />);
    fireEvent.click(screen.getByRole('button', { name: new RegExp(`^${trigger}$`) }));
    if (trigger.startsWith('kanban.addCard')) {
      const title = screen.getByRole('textbox', { name: 'kanban.cardTitle' });
      fireEvent.change(title, { target: { value: 'Carte en vol' } });
      fireEvent.keyDown(title, { key: 'Enter' });
    }
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(url, expect.objectContaining({ method: 'PUT' })), { timeout: 2000 });

    rerender(<Pad padId="pad-b" data={second} onDataChange={onDataChange} />);
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    await act(async () => {
      pending.resolve({ ok: false, status: 409 } as Response);
      await pending.promise;
    });

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('snapshots the server version before a user-approved local draft overwrite', async () => {
    // Routed by URL rather than call order: KanbanPad also fires a
    // relations GET on mount (#542), interleaved with the calls below.
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      if (input === '/api/pad/pad-conflict/relations') {
        return { ok: true, status: 200, json: async () => [] } as Response;
      }
      if (input === '/api/pad/pad-conflict/versions/snapshot') {
        return { ok: true, status: 200, json: async () => ({ id: 'snapshot-1' }) } as Response;
      }
      if (input === url.replace('pad-a', 'pad-conflict')) {
        return { ok: true, status: 200, json: async () => ({ updated_at: 'server-v3' }) } as Response;
      }
      return { ok: true, status: 200, json: async () => ({ updated_at: 'server-v2' }) } as Response;
    });
    vi.stubGlobal('fetch', fetchMock);
    // The stale draft must differ from the server body: an identical
    // draft is our own landed save and no longer counts as a conflict.
    const staleDraft = name === 'KanbanPad'
      ? { ...first, columns: [{ id: 'todo', title: 'Todo', cards: [{ id: 'draft-card', title: 'Brouillon' }] }] }
      : { ...first, tasks: [{ id: 'draft-task', name: 'Brouillon', start: '2026-01-01', end: '2026-01-02', progress: 0 }] };
    writeStructuredPadDraft('pad-conflict', staleDraft, 'old-server-version');
    const Pad = Component as unknown as StructuredPadComponent;
    render(<Pad padId="pad-conflict" data={{ ...first, updated_at: 'server-v2' }} onDataChange={vi.fn()} />);

    fireEvent.click(screen.getByRole('button', { name: /overwriteServer/ }));

    // KanbanPad also fires a relations GET on mount (#542): it runs
    // alongside the three app calls below, not in their place. Filter it
    // out so this still checks only the save sequence's own order.
    const appCalls = () => fetchMock.mock.calls.filter(([input]) => input !== '/api/pad/pad-conflict/relations');
    await waitFor(() => expect(appCalls()).toHaveLength(3), { timeout: 2000 });
    expect(appCalls().map(([input]) => input)).toEqual([
      '/api/pad/pad-conflict',
      '/api/pad/pad-conflict/versions/snapshot',
      url.replace('pad-a', 'pad-conflict'),
    ]);
    expect(JSON.parse(appCalls()[2]![1]?.body as string).expected_updated_at).toBe('server-v2');
  });
});
