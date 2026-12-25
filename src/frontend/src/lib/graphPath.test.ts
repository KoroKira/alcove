import { describe, expect, it } from 'vitest';
import { shortestPath } from './graphPath';

const adj = new Map<string, string[]>([
  ['a', ['b', 'c']], ['b', ['a', 'd']], ['c', ['a', 'd', 'e']],
  ['d', ['b', 'c', 'f']], ['e', ['c']], ['f', ['d']], ['z', []],
]);

describe('shortestPath', () => {
  it('trouve le plus court chemin', () => {
    expect(shortestPath(adj, 'a', 'f')).toEqual(['a', 'b', 'd', 'f']);
    expect(shortestPath(adj, 'e', 'f')).toEqual(['e', 'c', 'd', 'f']);
  });
  it('même note = chemin trivial', () => {
    expect(shortestPath(adj, 'a', 'a')).toEqual(['a']);
  });
  it('aucun chemin = null', () => {
    expect(shortestPath(adj, 'a', 'z')).toBeNull();
    expect(shortestPath(adj, 'a', 'inconnu')).toBeNull();
  });
});
