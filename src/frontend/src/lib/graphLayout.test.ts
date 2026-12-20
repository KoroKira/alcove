import { describe, expect, it } from 'vitest';
import {
  buildGraphLayout, clampScale, nodeRadius, CLUSTER_MAX, MAX_CONCEPTS, MAX_SCALE, MIN_SCALE,
  type GraphInputEdge, type GraphInputNode,
} from './graphLayout';

const node = (id: string, label: string, tags: string[] = []): GraphInputNode => ({
  id, label, type: 'document', is_scratch: false, created_at: null, tags,
});

// Guilhem's example (2026-12-19): dishes must be visibly connected by
// the subjects they share, not float as unrelated dots.
function cuisineFixture() {
  const nodes = [
    node('tartiflette', 'Tartiflette savoyarde', ['cuisine', 'fromage', 'recette']),
    node('raclette', 'Raclette party', ['cuisine', 'fromage']),
    node('fondue', 'Fondue moitié-moitié', ['cuisine', 'fromage', 'recette']),
    node('burger', 'Burger maison', ['cuisine', 'viande', 'recette']),
    node('steak', 'Steak frites', ['cuisine', 'viande']),
    node('salade', 'Salade César', ['cuisine', 'recette']),
    node('code1', 'Refonte API', ['dev']),
    node('code2', 'Revue de code', ['dev']),
    node('code3', 'Code review checklist', ['dev']),
    node('orphelin', 'Note perdue'),
  ];
  const edges: GraphInputEdge[] = [
    { from: 'tartiflette', to: 'raclette', kind: 'semantic', score: 0.82 },
    { from: 'raclette', to: 'fondue', kind: 'semantic', score: 0.85 },
    { from: 'burger', to: 'steak', kind: 'semantic', score: 0.8 },
    { from: 'code1', to: 'code2', kind: 'semantic', score: 0.9 },
    { from: 'code2', to: 'code3', kind: 'semantic', score: 0.88 },
  ];
  return { nodes, edges };
}

describe('buildGraphLayout', () => {
  it('creates shared-subject concept nodes from tags (cuisine/fromage)', () => {
    const { nodes, edges } = cuisineFixture();
    const layout = buildGraphLayout(nodes, edges);
    const labels = layout.concepts.map(c => c.label);
    expect(labels).toContain('cuisine');
    expect(labels).toContain('fromage');
    const cuisine = layout.concepts.find(c => c.label === 'cuisine');
    expect(cuisine?.count).toBe(6);
    expect(cuisine?.memberIds).toContain('tartiflette');
    expect(cuisine?.memberIds).toContain('burger');
    // Concept sits near its members, not at the origin.
    const members = (cuisine?.memberIds || []).map(id => layout.byId.get(id)).filter(Boolean);
    const cx = members.reduce((s, n) => s + (n?.x || 0), 0) / members.length;
    expect(Math.abs((cuisine?.x || 0) - cx)).toBeLessThan(1);
  });

  it('names clusters by their dominant subject', () => {
    const { nodes, edges } = cuisineFixture();
    const layout = buildGraphLayout(nodes, edges);
    const labels = layout.clusters.map(c => c.label);
    expect(labels.some(l => l === 'cuisine' || l === 'fromage' || l === 'dev')).toBe(true);
  });

  it('keeps isolated pads in an unlinked cluster, grouped by tag when possible', () => {
    const { nodes, edges } = cuisineFixture();
    const layout = buildGraphLayout(nodes, edges);
    const orphan = layout.byId.get('orphelin');
    const cluster = layout.clusters.find(c => c.id === orphan?.clusterId);
    expect(cluster?.labelKind).toBe('unlinked');
    expect(cluster?.label).toBeNull();
  });

  it('is deterministic: same input, same picture', () => {
    const { nodes, edges } = cuisineFixture();
    const a = buildGraphLayout(nodes, edges);
    const b = buildGraphLayout(nodes, edges);
    expect(a.nodes.map(n => [n.id, n.x, n.y])).toEqual(b.nodes.map(n => [n.id, n.x, n.y]));
    expect(a.clusters.map(c => [c.label, c.cx, c.cy])).toEqual(b.clusters.map(c => [c.label, c.cx, c.cy]));
  });

  it('excludes generic tags and caps concepts', () => {
    const nodes: GraphInputNode[] = [];
    for (let i = 0; i < 300; i++) {
      nodes.push(node(`n${i}`, `Sujet numero ${i}`, ['note', 'projet', `theme-${i % 80}`]));
    }
    const layout = buildGraphLayout(nodes, []);
    expect(layout.concepts.length).toBeLessThanOrEqual(MAX_CONCEPTS);
    expect(layout.concepts.map(c => c.label)).not.toContain('note');
    expect(layout.concepts.map(c => c.label)).not.toContain('projet');
  });

  it('splits giant communities so no disc exceeds CLUSTER_MAX', () => {
    const nodes: GraphInputNode[] = [];
    const edges: GraphInputEdge[] = [];
    for (let i = 0; i < 900; i++) {
      nodes.push(node(`n${i}`, `Pad ${i}`, ['masse']));
      if (i > 0) edges.push({ from: `n${i - 1}`, to: `n${i}`, kind: 'semantic', score: 0.9 });
      if (i > 5) edges.push({ from: `n${i - 5}`, to: `n${i}`, kind: 'semantic', score: 0.85 });
    }
    const layout = buildGraphLayout(nodes, edges);
    expect(layout.clusters.length).toBeGreaterThan(1);
    for (const cluster of layout.clusters) {
      expect(cluster.count).toBeLessThanOrEqual(CLUSTER_MAX);
    }
    expect(layout.nodes).toHaveLength(900);
  });

  it('lays out a dense thematic 5,320-pad library in bounded time', () => {
    // Synthetic dense themes, mirroring the capture fixture: 24 themes,
    // semantic edges inside themes, shared tags, some isolates.
    const nodes: GraphInputNode[] = [];
    const edges: GraphInputEdge[] = [];
    let seed = 42;
    const rand = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; };
    const themes = 24;
    for (let i = 0; i < 5320; i++) {
      const theme = i % themes;
      nodes.push(node(`p${i}`, `Theme ${theme} note ${i}`, [`theme-${theme}`, i % 7 === 0 ? 'recette' : 'reference']));
    }
    for (let i = 0; i < 5320; i++) {
      if (i % 11 === 0) continue; // isolates
      for (let k = 0; k < 3; k++) {
        const j = i + themes * (1 + Math.floor(rand() * 8));
        if (j < 5320) edges.push({ from: `p${i}`, to: `p${j}`, kind: 'semantic', score: 0.7 + rand() * 0.25 });
      }
    }
    const started = performance.now();
    const layout = buildGraphLayout(nodes, edges);
    const elapsed = performance.now() - started;
    expect(layout.nodes).toHaveLength(5320);
    expect(layout.clusters.length).toBeGreaterThan(10);
    for (const cluster of layout.clusters) expect(cluster.count).toBeLessThanOrEqual(CLUSTER_MAX);
    for (const n of layout.nodes) {
      expect(Number.isFinite(n.x)).toBe(true);
      expect(Number.isFinite(n.y)).toBe(true);
    }
    // Generous ceiling for CI noise; measured locally far below this.
    expect(elapsed).toBeLessThan(3000);
  });

  it('merges server content concepts with provenance kind (#341)', () => {
    // Same dishes, but no tag/title carries the shared subjects:
    // the server aggregated them from pad bodies.
    const nodes = [
      node('tartiflette', 'Tartiflette savoyarde', ['cuisine']),
      node('raclette', 'Raclette party', ['cuisine']),
      node('fondue', 'Fondue moitié-moitié', ['cuisine']),
      node('burger', 'Burger maison'),
      node('salade', 'Salade César'),
    ];
    const layout = buildGraphLayout(nodes, [], [
      {
        label: 'fromage', kind: 'content', count: 5,
        member_ids: ['tartiflette', 'raclette', 'fondue', 'burger', 'salade'],
      },
      {
        label: 'viande', kind: 'content', count: 4,
        member_ids: ['tartiflette', 'raclette', 'burger', 'salade', 'ghost'],
      },
      // Duplicate of a title term / too few real members: dropped.
      { label: 'cuisine', kind: 'content', count: 3, member_ids: ['tartiflette', 'raclette', 'fondue'] },
      { label: 'rare', kind: 'content', count: 9, member_ids: ['burger', 'ghost'] },
    ]);
    const fromage = layout.concepts.find(c => c.label === 'fromage');
    expect(fromage?.kind).toBe('content');
    expect(fromage?.count).toBe(5);
    expect(fromage?.memberIds).toContain('tartiflette');
    const viande = layout.concepts.find(c => c.label === 'viande');
    expect(viande?.kind).toBe('content');
    // Exact server count kept, unknown member id filtered out.
    expect(viande?.count).toBe(4);
    expect(viande?.memberIds).not.toContain('ghost');
    expect(layout.concepts.map(c => c.label)).not.toContain('rare');
    expect(layout.concepts.filter(c => c.label === 'cuisine')).toHaveLength(1);
    expect(layout.concepts.find(c => c.label === 'cuisine')?.kind).toBe('tag');
    expect(layout.concepts.length).toBeLessThanOrEqual(MAX_CONCEPTS);
    // Content affinity: with no semantic edges at all, the dishes
    // still land in one theme disc instead of the unlinked pile.
    expect(layout.byId.get('tartiflette')?.clusterId)
      .toBe(layout.byId.get('burger')?.clusterId);
    expect(layout.clusters.find(
      c => c.id === layout.byId.get('tartiflette')?.clusterId,
    )?.labelKind).not.toBe('unlinked');
  });

  it('puts truly unlinked pads on the periphery, not in the core', () => {
    const nodes: GraphInputNode[] = [];
    const edges: GraphInputEdge[] = [];
    for (let i = 0; i < 400; i++) {
      nodes.push(node(`c${i}`, `Coeur ${i}`, [`theme-${i % 8}`]));
      if (i > 0) edges.push({ from: `c${i - 1}`, to: `c${i}`, kind: 'semantic', score: 0.85 });
    }
    for (let i = 0; i < 120; i++) nodes.push(node(`o${i}`, `Orphelin ${i}`));
    const layout = buildGraphLayout(nodes, edges);
    const radius = (id: string) => {
      const n = layout.byId.get(id);
      return Math.hypot(n?.x || 0, n?.y || 0);
    };
    const coreRadii = Array.from({ length: 400 }, (_, i) => radius(`c${i}`)).sort((a, b) => a - b);
    const orphanRadii = Array.from({ length: 120 }, (_, i) => radius(`o${i}`));
    // Every orphan sits outside the core's median radius.
    expect(Math.min(...orphanRadii)).toBeGreaterThan(coreRadii[200] as number);
  });

  it('is organic, not a shelf-packed rectangle', () => {
    const { nodes, edges } = cuisineFixture();
    const many: GraphInputNode[] = [];
    const manyEdges: GraphInputEdge[] = [];
    for (let i = 0; i < 900; i++) {
      many.push(node(`m${i}`, `Sujet ${i % 30} note ${i}`, [`sujet-${i % 30}`]));
      if (i >= 30) manyEdges.push({ from: `m${i - 30}`, to: `m${i}`, kind: 'semantic', score: 0.85 });
    }
    void nodes; void edges;
    const layout = buildGraphLayout(many, manyEdges);
    // Cluster centres must not share shelf rows: distinct y values.
    const ys = new Set(layout.clusters.map(c => Math.round(c.cy / 10)));
    expect(ys.size).toBeGreaterThan(layout.clusters.length / 3);
    // Linked pads land closer than random pairs (springs did work).
    const dist = (a: string, b: string) => {
      const na = layout.byId.get(a); const nb = layout.byId.get(b);
      return Math.hypot((na?.x || 0) - (nb?.x || 0), (na?.y || 0) - (nb?.y || 0));
    };
    const linked = manyEdges.slice(0, 60).map(e => dist(e.from, e.to));
    const random = Array.from({ length: 60 }, (_, i) => dist(`m${i}`, `m${899 - i}`));
    const mean = (xs: number[]) => xs.reduce((a, b) => a + b, 0) / xs.length;
    expect(mean(linked)).toBeLessThan(mean(random));
  });

  it('handles empty and single-pad graphs', () => {
    expect(buildGraphLayout([], []).nodes).toHaveLength(0);
    const single = buildGraphLayout([node('a', 'Solo')], []);
    expect(single.nodes).toHaveLength(1);
    expect(single.clusters).toHaveLength(1);
  });
});

describe('nodeRadius', () => {
  it('grows with degree and stays capped', () => {
    expect(nodeRadius(0)).toBeLessThan(nodeRadius(4));
    expect(nodeRadius(4)).toBeLessThan(nodeRadius(16));
    expect(nodeRadius(10000)).toBeLessThanOrEqual(7.5);
  });
});

describe('clampScale', () => {
  it('allows very wide zoom-out and bounded zoom-in', () => {
    expect(clampScale(0.0001)).toBe(MIN_SCALE);
    expect(clampScale(100)).toBe(MAX_SCALE);
    expect(clampScale(0.5)).toBe(0.5);
    expect(MIN_SCALE).toBeLessThan(0.05);
  });
});
