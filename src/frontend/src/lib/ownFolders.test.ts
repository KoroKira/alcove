import { describe, expect, it } from 'vitest';
import { buildOwnFolders } from './ownFolders';

describe('buildOwnFolders', () => {
  it('combines explicit folders with owned pads from both sources, excluding shared-only folders', () => {
    const own = buildOwnFolders(
      ['Empty'],
      [{ ownerId: 'me', folder: 'Local' }, { ownerId: 'other', folder: 'Mixed' }],
      [
        { ownerId: 'me', folder: 'Mixed' },
        { ownerId: 'other', folder: 'Shared' },
        { ownerId: 'me' },
      ],
      'me',
    );
    expect(own).toEqual(new Set(['Empty', 'Local', 'Mixed']));
    expect(own.has('local')).toBe(false);
  });

  it.each([undefined, ''])('keeps only explicit folders without a user ID (%s)', id => {
    expect(buildOwnFolders(['Empty'], [{ ownerId: '', folder: 'Pending' }], null, id))
      .toEqual(new Set(['Empty']));
  });
});
