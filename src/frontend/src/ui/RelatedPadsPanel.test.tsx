import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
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
});
