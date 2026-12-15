import { describe, expect, it } from 'vitest';
import { buildGuestUrl, isGuestPath, parseGuestToken } from './guestLink';

describe('guestLink', () => {
  it('builds the fragment form so the token never reaches the server', () => {
    expect(buildGuestUrl('https://app.example.test', 'tok en/+')).toBe(
      'https://app.example.test/guest#tok%20en%2F%2B',
    );
    expect(buildGuestUrl('https://app.example.test/', 'abc')).toBe(
      'https://app.example.test/guest#abc',
    );
  });

  it('parses fragment, path and query forms, fragment first', () => {
    expect(parseGuestToken({ pathname: '/guest', hash: '#abc', search: '' })).toBe('abc');
    expect(parseGuestToken({ pathname: '/guest/abc', hash: '', search: '' })).toBe('abc');
    expect(parseGuestToken({ pathname: '/guest', hash: '', search: '?token=abc' })).toBe('abc');
    expect(
      parseGuestToken({ pathname: '/guest/path', hash: '#frag', search: '?token=q' }),
    ).toBe('frag');
    expect(parseGuestToken({ pathname: '/guest', hash: '', search: '' })).toBe('');
  });

  it('recognizes guest paths only', () => {
    expect(isGuestPath('/guest')).toBe(true);
    expect(isGuestPath('/guest/abc')).toBe(true);
    expect(isGuestPath('/guests')).toBe(false);
    expect(isGuestPath('/capture')).toBe(false);
  });
});
