import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import ProvenanceLine, { hasProvenance } from './ProvenanceLine';

// No local react-i18next mock: vitest isolate:false leaks module
// mocks between files, so assertions accept any t() shape (raw key,
// key:value, or the defaultValue fallback).
const fields = {
  sourceUrl: 'https://www.youtube.com/watch?v=abc',
  sourceType: 'youtube',
  sourceAuthor: 'Arte',
  sourceTransform: 'subtitles',
  ingestedAt: '2026-12-10T10:00:00Z',
};

describe('ProvenanceLine', () => {
  it('compact: type, author, transform and date on one line', () => {
    render(<ProvenanceLine {...fields} />);
    const line = screen.getByTitle(/Arte/);
    expect(line.textContent).toMatch(/youtube/i);
    expect(line.textContent).toContain('Arte');
    expect(line.textContent).toMatch(/subtitles/i);
    expect(line.textContent).toMatch(/2026/);
    expect(line.textContent).not.toContain('youtube.com'); // type replaces host
  });

  it('full: labelled source link, author, transform, added date', () => {
    const { container } = render(<ProvenanceLine {...fields} variant="full" />);
    const link = screen.getByRole('link', { name: 'youtube.com' });
    expect(link.getAttribute('href')).toBe(fields.sourceUrl);
    // A key-only t() mock drops interpolated values; accept either.
    expect(container.textContent).toMatch(/provenance\.author|Arte/);
    expect(container.textContent).toMatch(/provenance\.transform|subtitles/i);
    expect(container.textContent).toMatch(/provenance\.addedOn|2026/);
  });

  it('renders nothing without provenance data (never invented)', () => {
    const { container } = render(<ProvenanceLine sourceUrl="https://example.com" />);
    expect(container.firstChild).toBeNull();
    expect(hasProvenance({})).toBe(false);
    expect(hasProvenance({ sourceAuthor: 'X' })).toBe(true);
  });

  it('unknown type/transform fall back to the raw value', () => {
    render(<ProvenanceLine sourceType="rss" sourceTransform="summarize-v2" />);
    expect(screen.getByTitle(/rss/)).toBeTruthy();
  });
});
