import { describe, expect, it } from 'vitest';
import { formatTitle } from './format';

describe('formatTitle', () => {
  it('laisse les titres courts', () => expect(formatTitle('Cours')).toBe('Cours'));
  it('tronque', () => expect(formatTitle('abcdef', { maxLength: 4 })).toBe('abc…'));
});
