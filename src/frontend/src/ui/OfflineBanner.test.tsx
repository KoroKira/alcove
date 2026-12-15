import React from 'react';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import OfflineBanner from './OfflineBanner';

describe('OfflineBanner', () => {
  it('announces the offline state as a live status', () => {
    render(<OfflineBanner />);
    const banner = screen.getByRole('status');
    expect(banner).toHaveAttribute('aria-live', 'polite');
    // Global i18n mock echoes the key.
    expect(banner).toHaveTextContent('offline');
    expect(banner.className).not.toContain('offline-banner--raised');
  });

  it('lifts above the demo pill when raised', () => {
    render(<OfflineBanner raised />);
    expect(screen.getByRole('status').className).toContain('offline-banner--raised');
  });
});
