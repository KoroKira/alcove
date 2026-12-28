import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import CommandPalette from './CommandPalette';
import { SharingPolicy, type Tab } from '../hooks/usePadTabs';
import { apiV1 } from '../api/client';

// Partial mock: vitest runs with isolate:false, so a full-module mock here
// leaks into other files sharing the worker (usePadTabs lost apiFetch and
// its initial query never resolved). Keep the real client, stub search only.
vi.mock('../api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client')>();
  return { ...actual, apiV1: { ...actual.apiV1, search: vi.fn().mockResolvedValue([]), searchAttachments: vi.fn().mockResolvedValue([]), searchAnswer: vi.fn().mockResolvedValue({ status: 'insufficient', query: '', terms: [], citations: [] }) } };
});

const callbacks = {
  onSelectPad: vi.fn(),
  onClose: vi.fn(),
  onNewCanvas: vi.fn(),
  onNewDocument: vi.fn(),
  onDailyNote: vi.fn(),
  onGraph: vi.fn(),
  onDashboard: vi.fn(),
  onToggleGrid: vi.fn(),
};

describe('CommandPalette accessibility', () => {
  it('does not badge New Canvas with ⌘N (that opens the template picker)', () => {
    render(<CommandPalette tabs={[]} {...callbacks} />);
    const option = screen.getByRole('option', { name: /command\.newCanvas/ });
    expect(option.textContent).not.toContain('⌘N');
    expect(option.textContent).toContain('⌘⇧D');
  });

  it('finds the blank drawing page when typing "dessin"', async () => {
    render(<CommandPalette tabs={[]} {...callbacks} />);
    const input = screen.getByRole('combobox', { name: 'command.placeholder' });
    fireEvent.change(input, { target: { value: 'dessin' } });
    const option = await screen.findByRole('option', { name: /command\.newCanvas/ });
    fireEvent.click(option);
    expect(callbacks.onNewCanvas).toHaveBeenCalled();
  });

  it('announces itself as a modal and keeps focus inside until it closes', () => {
    function Harness() {
      const [open, setOpen] = React.useState(false);
      return (
        <>
          <button onClick={() => setOpen(true)}>Open commands</button>
          {open && <CommandPalette tabs={[]} {...callbacks} onClose={() => setOpen(false)} />}
        </>
      );
    }

    render(<Harness />);
    const opener = screen.getByRole('button', { name: 'Open commands' });
    opener.focus();
    fireEvent.click(opener);

    const dialog = screen.getByRole('dialog', { name: 'command.placeholder' });
    const input = screen.getByRole('combobox', { name: 'command.placeholder' });
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    expect(input).toHaveFocus();

    // Options are reached with the arrow keys, so Tab never leaves the input.
    fireEvent.keyDown(input, { key: 'Tab', shiftKey: true });
    expect(input).toHaveFocus();
    fireEvent.keyDown(input, { key: 'Tab' });
    expect(input).toHaveFocus();

    fireEvent.keyDown(input, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });
});

const tab = (id: string, title: string, padType: NonNullable<Tab['padType']>, updatedAt: string): Tab => ({
  id, title, padType, updatedAt, createdAt: updatedAt, ownerId: 'u1', sharingPolicy: SharingPolicy.PRIVATE,
});

describe('CommandPalette listbox semantics', () => {
  const tabs = [
    tab('p-doc', 'Notes de projet', 'document', '2026-01-04'),
    tab('p-kan', 'Sprint 12', 'kanban', '2026-01-03'),
    tab('p-gan', 'Roadmap', 'gantt', '2026-01-02'),
    tab('p-tex', 'Article', 'latex', '2026-01-01'),
    tab('p-db', 'Contacts', 'database', '2025-12-31'),
    tab('p-can', 'Schéma', 'canvas', '2025-12-30'),
  ];

  it('labels every pad type correctly instead of calling them all canvases', () => {
    render(<CommandPalette tabs={tabs} {...callbacks} />);
    const label = (title: string) => screen.getByRole('option', { name: new RegExp(title) }).textContent;
    expect(label('Notes de projet')).toContain('command.typeDocument');
    expect(label('Sprint 12')).toContain('command.typeKanban');
    expect(label('Roadmap')).toContain('command.typeGantt');
    expect(label('Article')).toContain('command.typeLatex');
    expect(label('Contacts')).toContain('command.typeDatabase');
    expect(label('Schéma')).toContain('command.typeCanvas');
  });

  it('exposes the highlighted option to assistive technology and moves it with the arrows', () => {
    render(<CommandPalette tabs={tabs} {...callbacks} />);
    const input = screen.getByRole('combobox');
    const listbox = screen.getByRole('listbox');
    expect(input).toHaveAttribute('aria-controls', listbox.id);

    const options = screen.getAllByRole('option');
    expect(options[0]).toHaveAttribute('aria-selected', 'true');
    expect(input).toHaveAttribute('aria-activedescendant', options[0]!.id);

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(input).toHaveAttribute('aria-activedescendant', options[1]!.id);
    expect(options[1]).toHaveAttribute('aria-selected', 'true');
    expect(options[0]).toHaveAttribute('aria-selected', 'false');
    // Options are never extra Tab stops.
    options.forEach(option => expect(option).toHaveAttribute('tabindex', '-1'));
  });

  it('opens the highlighted pad with Enter and groups results', () => {
    const onSelectPad = vi.fn();
    const onClose = vi.fn();
    render(<CommandPalette tabs={tabs} {...callbacks} onSelectPad={onSelectPad} onClose={onClose} />);
    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'sprint' } });
    expect(screen.getAllByRole('group').length).toBeGreaterThan(0);
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onSelectPad).toHaveBeenCalledWith('p-kan', expect.objectContaining({ id: 'p-kan' }));
    expect(onClose).toHaveBeenCalled();
  });
});

describe('CommandPalette shortcuts reference entry', () => {
  it('offers the keyboard shortcuts reference and opens it on click', () => {
    const onShortcuts = vi.fn();
    const onClose = vi.fn();
    render(<CommandPalette tabs={[]} {...callbacks} onClose={onClose} onShortcuts={onShortcuts} />);
    const option = screen.getByRole('option', { name: /command\.openShortcuts/ });
    expect(option.textContent).toContain('⌘/');
    fireEvent.click(option);
    expect(onShortcuts).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('omits the entry when no shortcuts handler is wired', () => {
    render(<CommandPalette tabs={[]} {...callbacks} />);
    expect(screen.queryByRole('option', { name: /command\.openShortcuts/ })).not.toBeInTheDocument();
  });
});

describe('CommandPalette unified ⌘K full-text search', () => {
  it('shows full-text results with excerpts and opens the pad on Enter', async () => {
    vi.mocked(apiV1.search).mockResolvedValue([
      {
        pad_id: 'p-hidden',
        pad_name: 'Journal secret',
        name_match: false,
        matches: [{ element_id: 'e1', text: 'le mot marmotte', excerpt: 'le mot marmotte' }],
      },
    ]);
    const onSelectPad = vi.fn();
    const onClose = vi.fn();
    render(<CommandPalette tabs={[]} {...callbacks} onSelectPad={onSelectPad} onClose={onClose} />);
    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'marmotte' } });
    const option = await screen.findByRole('option', { name: /Journal secret/ });
    expect(option.textContent).toContain('marmotte');
    // Tous by default: scope null = legacy unscoped search.
    await waitFor(() => expect(apiV1.search).toHaveBeenCalledWith('marmotte', 50, null));
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onSelectPad).toHaveBeenCalledWith('p-hidden');
    expect(onClose).toHaveBeenCalled();
  });
});

describe('CommandPalette attachment search (#466)', () => {
  it('shows PDF hits with page citation and opens the parent pad', async () => {
    vi.mocked(apiV1.search).mockResolvedValue([]);
    vi.mocked(apiV1.searchAttachments).mockResolvedValueOnce([
      {
        pad_id: 'p-parent',
        pad_name: 'Notes fabrication',
        attachment_name: 'rapport.pdf',
        mime: 'application/pdf',
        page: 2,
        section: null,
        excerpt: 'le parametre zanzibar regle la fusion',
        source_pad_id: 'p-parent',
      },
    ]);
    const onSelectPad = vi.fn();
    const onClose = vi.fn();
    render(<CommandPalette tabs={[]} {...callbacks} onSelectPad={onSelectPad} onClose={onClose} />);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'zanzibar' } });
    const option = await screen.findByRole('option', { name: /rapport\.pdf/ });
    expect(option.textContent).toContain('zanzibar');
    expect(option.textContent).toContain('Notes fabrication');
    expect(apiV1.searchAttachments).toHaveBeenCalledWith('zanzibar', 20, null);
    fireEvent.click(option);
    expect(onSelectPad).toHaveBeenCalledWith('p-parent');
    expect(onClose).toHaveBeenCalled();
  });
});

describe('CommandPalette snippet cleanup (anti-slop)', () => {
  it('shows a clean plain-text snippet, not raw Markdown', async () => {
    vi.mocked(apiV1.search).mockResolvedValue([
      {
        pad_id: 'p-md',
        pad_name: 'Roadmap',
        name_match: false,
        matches: [{
          element_id: 'e1',
          text: 'jalon',
          excerpt: '## Jalon **alpha** : - [ ] relire [[Notes|les notes]] `urgent`',
        }],
      },
    ]);
    render(<CommandPalette tabs={[]} {...callbacks} />);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'jalon' } });
    const option = await screen.findByRole('option', { name: /Roadmap/ });
    expect(option.textContent).toContain('Jalon alpha : relire les notes urgent');
    expect(option.textContent).not.toContain('##');
    expect(option.textContent).not.toContain('**');
    expect(option.textContent).not.toContain('[[');
  });
});

describe('CommandPalette account / settings / export discoverability', () => {
  it('offers account (MCP), settings (restore) and full ZIP export, and runs them', () => {
    const onAccount = vi.fn();
    const onSettings = vi.fn();
    const onExportZip = vi.fn();
    const onClose = vi.fn();
    render(<CommandPalette tabs={[]} {...callbacks} onClose={onClose}
      onAccount={onAccount} onSettings={onSettings} onExportZip={onExportZip} />);
    fireEvent.click(screen.getByRole('option', { name: /command\.account/ }));
    expect(onAccount).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['MCP', /command\.account/],
    ['compte', /command\.account/],
    ['Réglages', /command\.settings/],
    ['restauration', /command\.settings/],
    ['Export', /command\.exportAll/],
  ])('finds the command when searching %s', (query, name) => {
    render(<CommandPalette tabs={[]} {...callbacks}
      onAccount={vi.fn()} onSettings={vi.fn()} onExportZip={vi.fn()} />);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: query } });
    expect(screen.getByRole('option', { name })).toBeInTheDocument();
  });

  it('runs settings and export from their options', () => {
    const onSettings = vi.fn();
    const onExportZip = vi.fn();
    render(<CommandPalette tabs={[]} {...callbacks}
      onAccount={vi.fn()} onSettings={onSettings} onExportZip={onExportZip} />);
    fireEvent.click(screen.getByRole('option', { name: /command\.settings/ }));
    expect(onSettings).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('option', { name: /command\.exportAll/ }));
    expect(onExportZip).toHaveBeenCalledTimes(1);
  });

  it('omits them when no handler is wired (signed out / demo)', () => {
    render(<CommandPalette tabs={[]} {...callbacks} />);
    expect(screen.queryByRole('option', { name: /command\.account/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /command\.settings/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /command\.exportAll/ })).not.toBeInTheDocument();
  });
});

describe('CommandPalette create-from-search', () => {
  it('offers to create the searched pad when nothing matches, and Enter creates it', async () => {
    vi.mocked(apiV1.search).mockResolvedValue([]);
    const onCreatePadWithTitle = vi.fn();
    const onClose = vi.fn();
    render(<CommandPalette tabs={[]} {...callbacks} onClose={onClose}
      onCreatePadWithTitle={onCreatePadWithTitle} />);
    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: '  Idée marmotte  ' } });
    const option = screen.getByRole('option', { name: /command\.createDocumentNamed:Idée marmotte/ });
    expect(option).toHaveAttribute('aria-selected', 'true');
    expect(input).toHaveAttribute('aria-activedescendant', option.id);
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onCreatePadWithTitle).toHaveBeenCalledWith('Idée marmotte');
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('keeps create as the last, arrow-reachable action when there are results', () => {
    vi.mocked(apiV1.search).mockResolvedValue([]);
    const onCreatePadWithTitle = vi.fn();
    const tabs = [tab('p-doc', 'Notes de projet', 'document', '2026-01-04')];
    render(<CommandPalette tabs={tabs} {...callbacks} onCreatePadWithTitle={onCreatePadWithTitle} />);
    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'Notes' } });
    const options = screen.getAllByRole('option');
    const create = screen.getByRole('option', { name: /command\.createDocumentNamed:Notes/ });
    expect(options[options.length - 1]).toBe(create);
    for (let i = 0; i < options.length - 1; i++) {
      fireEvent.keyDown(input, { key: 'ArrowDown' });
    }
    expect(create).toHaveAttribute('aria-selected', 'true');
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onCreatePadWithTitle).toHaveBeenCalledWith('Notes');
  });

  it('hides create when a pad already has exactly that title', () => {
    vi.mocked(apiV1.search).mockResolvedValue([]);
    const tabs = [tab('p-road', 'Roadmap', 'document', '2026-01-04')];
    render(<CommandPalette tabs={tabs} {...callbacks} onCreatePadWithTitle={vi.fn()} />);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'roadmap' } });
    expect(screen.queryByRole('option', { name: /command\.createDocumentNamed/ })).not.toBeInTheDocument();
  });

  it('shows no create action on an empty query or without a handler', async () => {
    vi.mocked(apiV1.search).mockResolvedValue([]);
    const { rerender } = render(
      <CommandPalette tabs={[]} {...callbacks} onCreatePadWithTitle={vi.fn()} />,
    );
    expect(screen.queryByRole('option', { name: /command\.createDocumentNamed/ })).not.toBeInTheDocument();
    rerender(<CommandPalette tabs={[]} {...callbacks} />);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'zzzqqq' } });
    expect(screen.queryByRole('option', { name: /command\.createDocumentNamed/ })).not.toBeInTheDocument();
    expect(await screen.findByText('search.noResults')).toBeInTheDocument();
  });

  it('offers a blank canvas with the searched title next to the document', () => {
    vi.mocked(apiV1.search).mockResolvedValue([]);
    const onCreateCanvasWithTitle = vi.fn();
    const onClose = vi.fn();
    render(<CommandPalette tabs={[]} {...callbacks} onClose={onClose}
      onCreatePadWithTitle={vi.fn()} onCreateCanvasWithTitle={onCreateCanvasWithTitle} />);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'Schéma atelier' } });
    expect(screen.getByRole('option', { name: /command\.createDocumentNamed:Schéma atelier/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('option', { name: /command\.createCanvasNamed:Schéma atelier/ }));
    expect(onCreateCanvasWithTitle).toHaveBeenCalledWith('Schéma atelier');
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('caps the created title at 100 characters', () => {
    vi.mocked(apiV1.search).mockResolvedValue([]);
    const onCreatePadWithTitle = vi.fn();
    render(<CommandPalette tabs={[]} {...callbacks} onCreatePadWithTitle={onCreatePadWithTitle} />);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'x'.repeat(140) } });
    fireEvent.click(screen.getByRole('option', { name: /command\.createDocumentNamed/ }));
    expect(onCreatePadWithTitle).toHaveBeenCalledWith('x'.repeat(100));
  });
});

describe('CommandPalette accent-insensitive title search', () => {
  // Un utilisateur francophone tape souvent sans accents : « reunion »
  // doit trouver « Réunion équipe », comme les menus Select/Menu qui
  // replient déjà les accents.
  const tabs = [
    tab('p-reu', 'Réunion équipe', 'document', '2026-01-04'),
    tab('p-db', 'Base de données clients', 'database', '2026-01-03'),
    tab('p-oth', 'Roadmap', 'gantt', '2026-01-02'),
  ];

  it('finds accented titles from an unaccented query, and the reverse', () => {
    render(<CommandPalette tabs={tabs} {...callbacks} />);
    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'reunion equipe' } });
    expect(screen.getByRole('option', { name: /Réunion équipe/ })).toBeInTheDocument();
    fireEvent.change(input, { target: { value: 'donnees' } });
    expect(screen.getByRole('option', { name: /Base de données clients/ })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /Roadmap/ })).not.toBeInTheDocument();
    fireEvent.change(input, { target: { value: 'Équipe' } });
    expect(screen.getByRole('option', { name: /Réunion équipe/ })).toBeInTheDocument();
  });
});

describe('CommandPalette sourced answer (#467)', () => {
  it('shows cited passages for a question and opens the cited pad', async () => {
    vi.mocked(apiV1.search).mockResolvedValue([]);
    vi.mocked(apiV1.searchAnswer).mockResolvedValueOnce({
      status: 'ok', query: 'code du portail ?', terms: ['code', 'portail'],
      citations: [{
        n: 1, kind: 'attachment', pad_id: 'p-maison', pad_name: 'Maison',
        attachment_name: 'referentiel.pdf', page: 2, section: null,
        excerpt: 'Le code du portail est 4213.', coverage: 1,
      }],
    });
    const onSelectPad = vi.fn();
    const onClose = vi.fn();
    render(<CommandPalette tabs={[]} {...callbacks} onSelectPad={onSelectPad} onClose={onClose} />);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'code du portail ?' } });
    const citation = await screen.findByRole('button', { name: /4213/ });
    expect(citation.textContent).toContain('[1]');
    expect(citation.textContent).toContain('referentiel.pdf');
    expect(apiV1.searchAnswer).toHaveBeenCalledWith('code du portail ?', null);
    fireEvent.click(citation);
    expect(onSelectPad).toHaveBeenCalledWith('p-maison');
    expect(onClose).toHaveBeenCalled();
  });

  it('refuses explicitly when sources are insufficient', async () => {
    vi.mocked(apiV1.search).mockResolvedValue([]);
    vi.mocked(apiV1.searchAnswer).mockResolvedValueOnce({
      status: 'insufficient', query: 'secret introuvable ?', terms: ['secret'], citations: [],
    });
    render(<CommandPalette tabs={[]} {...callbacks} />);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'secret introuvable ?' } });
    expect(await screen.findByText('command.answerInsufficient')).toBeInTheDocument();
  });
});
