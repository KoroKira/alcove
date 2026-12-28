import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import VerificationPanel from './VerificationPanel';
import VerificationBadge from './VerificationBadge';
import { verificationFromWire } from '../lib/padVerification';

// No react-i18next mock (isolate:false leaks): assertions accept the
// raw key or the translated label, like ProvenanceLine.test.
const verifiedBody = {
  status: 'verified',
  verification: {
    status: 'verified',
    verified_by_name: 'Bob Editor',
    verified_at: '2026-12-20T10:00:00Z',
    expires_at: '2027-03-20T10:00:00Z',
    stale_at: null,
    verified_version_id: 'v1',
  },
  diff: { kind: 'text', changed: false, diff: '', truncated: false },
};

function stubFetch(body: unknown) {
  const fetchMock = vi.fn(
    async (_url: string, _init?: RequestInit) => ({
      ok: true,
      status: 200,
      json: async () => body,
    }),
  );
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('VerificationBadge', () => {
  it('shows status and date for each state', () => {
    const { container, rerender } = render(
      <VerificationBadge verification={{
        status: 'verified', verifiedAt: '2026-12-20T10:00:00Z',
      }} />,
    );
    expect(container.textContent).toMatch(/verification\.status\.verified|Vérifié|Verified/);
    expect(container.textContent).toMatch(/2026/);
    rerender(
      <VerificationBadge verification={{
        status: 'needs_review', verifiedAt: '2026-12-20T10:00:00Z',
        staleAt: '2026-12-27T10:00:00Z',
      }} />,
    );
    expect(container.querySelector('.verification-badge--needs_review')).toBeTruthy();
    expect(container.textContent).toMatch(/2026/);
  });

  it('wire mapping: absent/unverified stays undefined', () => {
    expect(verificationFromWire(null)).toBeUndefined();
    expect(verificationFromWire({ status: 'unverified' })).toBeUndefined();
    expect(verificationFromWire(verifiedBody.verification)?.verifiedByName)
      .toBe('Bob Editor');
  });
});

describe('VerificationPanel', () => {
  it('editor sees badge, verifier and the re-verify gesture', async () => {
    const fetchMock = stubFetch(verifiedBody);
    render(<VerificationPanel padId="pad-1" readOnly={false} />);
    await waitFor(() => {
      expect(screen.getByText(/Bob Editor/)).toBeTruthy();
    });
    const button = screen.getByRole('button', {
      name: /verification\.reverify|Revérifier|Re-verify/,
    });
    fireEvent.click(button);
    await waitFor(() => {
      const put = fetchMock.mock.calls.find(
        call => call[1]?.method === 'PUT',
      );
      expect(put).toBeTruthy();
      expect(String(put?.[0])).toContain('/api/pad/pad-1/verification');
      expect(JSON.parse(String(put?.[1]?.body)))
        .toEqual({ expires_in_days: 90 });
    });
  });

  it('read-only reader sees status, no action', async () => {
    stubFetch(verifiedBody);
    render(<VerificationPanel padId="pad-1" readOnly />);
    await waitFor(() => {
      expect(screen.getByText(/Bob Editor/)).toBeTruthy();
    });
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('unverified + read-only renders nothing; editor gets the gesture', async () => {
    stubFetch({ status: 'unverified', verification: null, diff: null });
    const { container, rerender } = render(
      <VerificationPanel padId="pad-1" readOnly />,
    );
    await waitFor(() => expect(container.firstChild).toBeNull());
    rerender(<VerificationPanel padId="pad-1" readOnly={false} />);
    await waitFor(() => {
      expect(screen.getByRole('button', {
        name: /verification\.verify|Vérifier|Verify/,
      })).toBeTruthy();
    });
  });

  it('needs_review shows the diff since verification', async () => {
    stubFetch({
      status: 'needs_review',
      verification: {
        ...verifiedBody.verification,
        status: 'needs_review',
        stale_at: '2026-12-27T10:00:00Z',
      },
      diff: {
        kind: 'text', changed: true,
        diff: '-ancien\n+nouveau', truncated: false,
      },
    });
    const { container } = render(
      <VerificationPanel padId="pad-1" readOnly />,
    );
    await waitFor(() => {
      expect(container.textContent).toContain('+nouveau');
    });
  });
});
