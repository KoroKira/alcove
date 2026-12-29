import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import MorningDigest from './MorningDigest';
import type { DailyDigest } from '../lib/reviewApi';

// No module mocks here: vitest runs with isolate:false, so a local
// react-i18next / reviewApi mock leaks (or is leaked over) depending
// on file order — that is exactly how this suite first failed in CI
// while passing alone. The loader is injected via prop and the
// assertions accept any t() mock shape (key, key:count, or label).
const payload: DailyDigest = {
  today: 20000,
  generated_at: '2026-12-15T08:00:00Z',
  review: {
    total: 20,
    due_today: 12,
    due_this_week: 4,
    next_due_day: 19999,
    due_cards: [{
      question: "Qu'est-ce que l'entropie ?",
      pad_id: 'pad-thermo',
      pad_title: 'Thermo',
      due_day: 19999,
      overdue_days: 1,
      state: 'review',
    }],
  },
  dormant_folders: [{
    folder: 'Thermo',
    pad_count: 3,
    last_touched_at: '2026-11-15T08:00:00Z',
    days_dormant: 30,
    pads: [{ pad_id: 'pad-carnot', title: 'Cycle de Carnot', pad_type: 'document', updated_at: '2026-11-15T08:00:00Z' }],
  }],
  dormant_folder_count: 2,
};

describe('MorningDigest', () => {
  it('shows due count, first due question and dormant folder, without streak wording', async () => {
    const onSelectPad = vi.fn();
    const onOpenFolder = vi.fn();
    const onStartReview = vi.fn();
    const { container } = render(
      <MorningDigest
        onSelectPad={onSelectPad}
        onOpenFolder={onOpenFolder}
        onStartReview={onStartReview}
        loadDigest={async () => payload}
      />,
    );
    await waitFor(() => expect(screen.getByText(/digest\.dueToday/)).toBeTruthy());
    expect(screen.getByText(/digest\.dueThisWeek/)).toBeTruthy();
    expect(screen.getByText(/digest\.dormantDays/)).toBeTruthy();
    expect(screen.getByText(/digest\.moreDormant/)).toBeTruthy();
    expect(container.textContent).not.toMatch(/streak/i);

    fireEvent.click(screen.getByText("Qu'est-ce que l'entropie ?"));
    expect(onSelectPad).toHaveBeenCalledWith('pad-thermo');
    fireEvent.click(screen.getByText('Cycle de Carnot'));
    expect(onSelectPad).toHaveBeenCalledWith('pad-carnot');
    fireEvent.click(screen.getByTitle(/digest\.openFolder/));
    expect(onOpenFolder).toHaveBeenCalledWith('Thermo');
    fireEvent.click(screen.getByText(/digest\.reviewCta/));
    expect(onStartReview).toHaveBeenCalled();
  });

  it('renders nothing when nothing is due and nothing is dormant', async () => {
    const loadDigest = vi.fn(async (): Promise<DailyDigest> => ({
      ...payload,
      review: { ...payload.review, due_today: 0, due_cards: [] },
      dormant_folders: [],
      dormant_folder_count: 0,
    }));
    const { container } = render(
      <MorningDigest onSelectPad={vi.fn()} onOpenFolder={vi.fn()} loadDigest={loadDigest} />,
    );
    await waitFor(() => expect(loadDigest).toHaveBeenCalled());
    expect(container.firstChild).toBeNull();
  });
});

it('opens and handles a stale-only digest, refreshing after each human action', async () => {
  const onSelectPad = vi.fn();
  const item = { pad_id: 'p1', title: 'Carnot', reason: 'expired' as const, since: '2026-01-01' };
  const page = { expired: 1, unverified: 1, old_days: 90, snooze_days: 7, offset: 0,
    items: [item, { ...item, title: 'Joule', pad_id: 'p2', reason: 'unverified' as const }] };
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json({ days: 7 }))
    .mockResolvedValueOnce(Response.json({ ...page, expired: 0, items: page.items.slice(1) }))
    .mockResolvedValueOnce(Response.json({ status: 'verified', verification: null }))
    .mockResolvedValueOnce(Response.json({ ...page, expired: 0, unverified: 0, items: [] }));
  vi.stubGlobal('fetch', fetcher);
  try {
    const { container } = render(<MorningDigest onSelectPad={onSelectPad} onOpenFolder={vi.fn()}
      loadDigest={async () => ({ ...payload, review: { ...payload.review, due_today: 0 },
        dormant_folders: [], stale_knowledge: page })} />);
    fireEvent.click(await screen.findByText('Carnot'));
    expect(onSelectPad).toHaveBeenCalledWith('p1');
    fireEvent.click(screen.getAllByText(/staleKnowledge.snooze/)[0]!);
    await waitFor(() => expect(screen.queryByText('Carnot')).toBeNull());
    expect(fetcher.mock.calls[0]![0]).toContain('/review/stale/p1/snooze');
    fireEvent.click(screen.getByText(/staleKnowledge.verify/));
    await waitFor(() => expect(container.firstChild).toBeNull());
    expect(fetcher.mock.calls[2]![0]).toContain('/pad/p2/verification');
    expect(JSON.parse(fetcher.mock.calls[2]![1].body)).toEqual({ expires_in_days: 90 });
  } finally {
    vi.unstubAllGlobals();
  }
});
