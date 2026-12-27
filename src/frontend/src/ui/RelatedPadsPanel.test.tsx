import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import RelatedPadsPanel from './RelatedPadsPanel';

describe('RelatedPadsPanel', () => {
  it('shows neighbours with score and provenance, click opens the pad', () => {
    const onSelect = vi.fn();
    render(
      <RelatedPadsPanel
        related={[{ pad_id: 'p1', pad_name: 'Caloducs', score: 0.82, source_type: 'audio', source_author: 'Studio X' }]}
        notIndexed={false}
        onSelectPad={onSelect}
      />,
    );
    expect(screen.getByText('Caloducs')).toBeInTheDocument();
    expect(screen.getByText('82%')).toBeInTheDocument();
    expect(screen.getByText('audio · Studio X')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Caloducs'));
    expect(onSelect).toHaveBeenCalledWith('p1');
  });

  it('is honest when indexed but nothing is close', () => {
    render(<RelatedPadsPanel related={[]} notIndexed={false} />);
    expect(screen.getByText('documentPad.relatedNone')).toBeInTheDocument();
  });

  it('explains the not-indexed state instead of pretending', () => {
    render(<RelatedPadsPanel related={[]} notIndexed />);
    expect(screen.getByText('documentPad.relatedHint')).toBeInTheDocument();
  });

  it('renders nothing while loading', () => {
    const { container } = render(<RelatedPadsPanel related={null} notIndexed={false} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('is open by default on desktop, aria-expanded true', () => {
    render(<RelatedPadsPanel related={[]} notIndexed />);
    expect(screen.getByRole('button', { name: /documentPad.linkedContext/ })).toHaveAttribute('aria-expanded', 'true');
  });
});

// Audit iPhone 2026-12-27 : ouvert par défaut, le panneau (5 voisins ou
// l'astuce d'indexation) prenait le haut de l'écran au-dessus du document.
describe('RelatedPadsPanel on a phone (<= 768px)', () => {
  const RELATED = [1, 2, 3, 4, 5].map(i => ({ pad_id: `p${i}`, pad_name: `Pad ${i}`, score: 0.5 }));

  function stubPhone(matches: boolean) {
    vi.stubGlobal('matchMedia', vi.fn((query: string) => ({
      matches: matches && query.includes('768'),
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })));
  }

  afterEach(() => { vi.unstubAllGlobals(); });

  it('starts collapsed: header only, aria-expanded false, count still shown', () => {
    stubPhone(true);
    render(<RelatedPadsPanel related={RELATED} notIndexed={false} />);
    const header = screen.getByRole('button', { name: /documentPad.linkedContext/ });
    expect(header).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('Pad 1')).toBeNull();
    expect(screen.getByText('5')).toBeInTheDocument();
  });

  it('hides the not-indexed hint until opened', () => {
    stubPhone(true);
    render(<RelatedPadsPanel related={[]} notIndexed />);
    expect(screen.queryByText('documentPad.relatedHint')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /documentPad.linkedContext/ }));
    expect(screen.getByText('documentPad.relatedHint')).toBeInTheDocument();
  });

  it('opens on tap with aria-expanded true and aria-controls on the list', () => {
    stubPhone(true);
    render(<RelatedPadsPanel related={RELATED} notIndexed={false} />);
    const header = screen.getByRole('button', { name: /documentPad.linkedContext/ });
    fireEvent.click(header);
    expect(header).toHaveAttribute('aria-expanded', 'true');
    const list = screen.getByRole('list');
    expect(header.getAttribute('aria-controls')).toBe(list.id);
    expect(screen.getAllByRole('listitem')).toHaveLength(5);
  });

  it('stays open by default when the query does not match (desktop)', () => {
    stubPhone(false);
    render(<RelatedPadsPanel related={RELATED} notIndexed={false} />);
    expect(screen.getByText('Pad 1')).toBeInTheDocument();
  });
});
