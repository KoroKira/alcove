import { describe, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { listPads } from './library';

describe('listPads', () => {
  it('renvoie une liste vide par défaut', async () => {
    expect(await listPads()).toEqual([]);
  });

  it('renvoie les pads du serveur', async () => {
    vi.mocked(api.get).mockResolvedValueOnce({ items: [{ id: 1, title: 'A' }] });
    expect(await listPads()).toEqual([{ id: 1, title: 'A' }]);
  });

});
