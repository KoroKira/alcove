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
