import { describe, expect, it, vi, afterEach } from 'vitest';
import { browserTimeZone } from './timezone';

afterEach(() => {
  vi.restoreAllMocks();
});

describe('browserTimeZone (#469)', () => {
  it('returns the IANA name the browser reports', () => {
    vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(
      () => ({ resolvedOptions: () => ({ timeZone: 'America/Mexico_City' }) }) as Intl.DateTimeFormat,
    );
    expect(browserTimeZone()).toBe('America/Mexico_City');
  });

  it('returns undefined when the browser names no timezone', () => {
    vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(
      () => ({ resolvedOptions: () => ({ timeZone: undefined }) }) as unknown as Intl.DateTimeFormat,
    );
    expect(browserTimeZone()).toBeUndefined();
  });

  it('returns undefined instead of throwing on a broken Intl', () => {
    vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(() => {
      throw new Error('no Intl');
    });
    expect(browserTimeZone()).toBeUndefined();
  });
});
