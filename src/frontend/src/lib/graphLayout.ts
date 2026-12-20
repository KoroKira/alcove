// Deterministic, bounded layout for the knowledge graph (2026-12-20).
//
// Obsidian-like organic map, not an atlas of discs: communities seed a
// golden-angle spiral, then a capped force relaxation (grid repulsion,
// edge + concept springs, weak gravity/cohesion) lets clusters emerge
// from the links themselves. The shelf-packed discs shipped 2026-12-19
// read on iPhone as a rectangle of dots with a single "unlinked" label
// at 5,320 pads / 935 micro-communities, so discs are gone: clusters
// now only carry colour + a name at their centroid. Same input, same
// picture (no randomness), work bounded by iteration + degree caps.
//
//   1. Concept nodes from proven evidence only: tags shared by
//      >= 3 pads, title terms shared by >= 4 pads, and content terms
//      aggregated server-side from the materialised per-pad candidate
//      terms (#341, services/content_terms.py). No content scan here,
//      no invented labels: a concept only exists if pads literally
//      carry the word in their tag, title or body.
//   2. Communities by bounded label propagation over wikilink +
//      semantic edges (deterministic order, <= 15 passes). Oversized
//      communities are re-split on strong edges, then chunked, so no
//      cluster disc ever holds more than CLUSTER_MAX pads.
//   3. Isolated pads (degree 0) grouped by their dominant shared tag,
//      the rest in "unlinked" chunks instead of a random ring.
//   4. Cluster discs packed on a golden-angle spiral (largest first,
//      overlap-checked through a spatial grid); pads placed inside
//      their disc by phyllotaxis, hubs first. Same input, same picture,
//      every open — spatial memory survives reloads.
//
// Everything is capped: concepts, cluster size, concept membership kept
// for drawing, propagation passes. The payload itself is already capped
// server-side (10k nodes), so worst-case work here stays proportional
// to a bounded input.

export interface GraphInputNode {
  id: string;
  label: string;
  type: string;
  is_scratch?: boolean;
  created_at?: string | null;
  tags?: string[];
}

export interface GraphInputEdge {
  from: string;
  to: string;
  kind?: 'wikilink' | 'semantic';
  score?: number;
}

export interface PlacedNode extends GraphInputNode {
  x: number;
  y: number;
  degree: number;
  clusterId: string;
}

export interface GraphCluster {
  id: string;
  /** Display name; null means "unlinked" (the UI localises it). */
  label: string | null;
  labelKind: 'tag' | 'term' | 'hub' | 'unlinked';
  count: number;
  cx: number;
  cy: number;
  radius: number;
  hue: number;
  memberIds: string[];
}

export interface GraphServerConcept {
  label: string;
  kind: 'content';
  count: number;
  member_ids: string[];
}

export interface GraphConcept {
  id: string;
  label: string;
  kind: 'tag' | 'term' | 'content';
  count: number;
  x: number;
  y: number;
  /** Membership kept for drawing/focus, capped; `count` stays exact. */
  memberIds: string[];
}

export interface GraphLayout {
  nodes: PlacedNode[];
  byId: Map<string, PlacedNode>;
  clusters: GraphCluster[];
  concepts: GraphConcept[];
  adjacency: Map<string, string[]>;
  bounds: { minX: number; minY: number; maxX: number; maxY: number };
}

export const MAX_CONCEPTS = 48;
export const MAX_TAG_CONCEPTS = 24;
export const MAX_CONTENT_CONCEPTS = 18;
export const MAX_TERM_CONCEPTS = 6;
export const CONCEPT_MEMBERS_CAP = 400;
export const CLUSTER_MAX = 280;
export const UNLINKED_CHUNK = 350;
export const NODE_SPACING = 15;
export const MIN_SCALE = 0.02;
export const MAX_SCALE = 8;

export function clampScale(scale: number): number {
  return Math.max(MIN_SCALE, Math.min(MAX_SCALE, scale));
}

/** Screen radius of a pad: hubs visibly bigger, hard-capped (Obsidian). */
export function nodeRadius(degree: number): number {
  return Math.max(1.7, Math.min(7.5, 1.7 + Math.sqrt(Math.max(0, degree)) * 1.05));
}

// Tags/terms that describe the container, not a subject. A concept node
// labelled "note" or "projet" would connect everything and teach nothing.
const GENERIC_WORDS = new Set([
  'note', 'notes', 'pad', 'pads', 'doc', 'docs', 'document', 'documents',
  'projet', 'projets', 'project', 'projects', 'idee', 'idees', 'idea',
  'ideas', 'todo', 'draft', 'brouillon', 'untitled', 'sans-titre',
  'divers', 'misc', 'autre', 'autres', 'general', 'test', 'tests',
  'import', 'imported', 'archive', 'archives', 'perso', 'travail',
  'reference', 'references', 'ressource', 'ressources', 'lien', 'liens',
]);

const STOPWORDS = new Set([
  // fr
  'avec', 'sans', 'pour', 'dans', 'sur', 'sous', 'chez', 'vers', 'entre',
  'plus', 'moins', 'tres', 'trop', 'aussi', 'mais', 'donc', 'alors',
  'comme', 'quand', 'comment', 'pourquoi', 'quoi', 'qui', 'que', 'les',
  'des', 'une', 'aux', 'est', 'sont', 'etre', 'avoir', 'fait', 'faire',
  'cette', 'cet', 'ces', 'mon', 'ma', 'mes', 'ton', 'ta', 'tes', 'son',
  'sa', 'ses', 'notre', 'nos', 'votre', 'vos', 'leur', 'leurs', 'par',
  'pas', 'non', 'oui', 'tout', 'tous', 'toute', 'toutes', 'meme', 'jour',
  'jours', 'nouveau', 'nouvelle', 'premiere', 'premier', 'partie',
  // en
  'with', 'without', 'from', 'into', 'over', 'under', 'about', 'this',
  'that', 'these', 'those', 'have', 'has', 'had', 'will', 'would', 'can',
  'could', 'should', 'what', 'when', 'where', 'which', 'while', 'your',
  'yours', 'mine', 'ours', 'theirs', 'more', 'most', 'less', 'than',
  'then', 'them', 'they', 'been', 'being', 'were', 'was', 'are', 'and',
  'for', 'the', 'new', 'part', 'day', 'days',
]);

function normalizeWord(raw: string): string {
  return raw
    .toLowerCase()
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .trim();
}

export function titleTerms(label: string): string[] {
  const seen = new Set<string>();
  for (const part of normalizeWord(label).split(/[^a-z0-9]+/)) {
    if (part.length < 4 || STOPWORDS.has(part) || GENERIC_WORDS.has(part)) continue;
    if (/^\d+$/.test(part)) continue;
    seen.add(part);
  }
  return [...seen];
}

interface ConceptDraft {
  label: string;
  kind: 'tag' | 'term' | 'content';
  members: string[];
  /** Exact membership when `members` is capped (server concepts). */
  exactCount?: number;
}

function extractConcepts(
  nodes: GraphInputNode[],
  serverConcepts: GraphServerConcept[] = [],
): ConceptDraft[] {
  const n = nodes.length;
  const tagMembers = new Map<string, { label: string; members: string[] }>();
  const termMembers = new Map<string, string[]>();
  for (const node of nodes) {
    const seenTags = new Set<string>();
    for (const rawTag of node.tags || []) {
      const key = normalizeWord(rawTag.replace(/^#/, ''));
      if (!key || GENERIC_WORDS.has(key) || seenTags.has(key)) continue;
      seenTags.add(key);
      let entry = tagMembers.get(key);
      if (!entry) { entry = { label: rawTag.replace(/^#/, '').trim(), members: [] }; tagMembers.set(key, entry); }
      entry.members.push(node.id);
    }
    for (const term of titleTerms(node.label || '')) {
      let members = termMembers.get(term);
      if (!members) { members = []; termMembers.set(term, members); }
      members.push(node.id);
    }
  }
  // A word carried by a quarter of the library is a container, not a
  // subject; a word carried by 2 pads is an anecdote, not a concept.
  const tagCeiling = Math.max(60, Math.floor(n * 0.25));
  const termCeiling = Math.max(40, Math.floor(n * 0.2));
  const termFloor = n < 200 ? 3 : 4;
  const tags = [...tagMembers.values()]
    .filter(e => e.members.length >= 3 && e.members.length <= tagCeiling)
    .sort((a, b) => b.members.length - a.members.length || a.label.localeCompare(b.label))
    .slice(0, MAX_TAG_CONCEPTS)
    .map(e => ({ label: e.label, kind: 'tag' as const, members: e.members }));
  const tagKeys = new Set(tags.map(t => normalizeWord(t.label)));
  const terms = [...termMembers.entries()]
    .filter(([term, members]) => members.length >= termFloor && members.length <= termCeiling && !tagKeys.has(term))
    .sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]))
    .slice(0, MAX_TERM_CONCEPTS)
    .map(([term, members]) => ({ label: term, kind: 'term' as const, members }));
  // Content concepts (#341): aggregated server-side from materialised
  // body terms. Dedupe against tag/title labels so one word never
  // draws two pills; member ids are validated against the node set
  // (a truncated graph must not invent members) and the exact count
  // is kept for the pill/focus even when members are capped.
  const nodeIds = new Set(nodes.map(n => n.id));
  const knownKeys = new Set([
    ...tagKeys,
    ...terms.map(t => normalizeWord(t.label)),
  ]);
  const content: ConceptDraft[] = [];
  for (const concept of serverConcepts) {
    const key = normalizeWord(concept.label || '');
    if (!key || knownKeys.has(key) || GENERIC_WORDS.has(key)) continue;
    const members = [...new Set(concept.member_ids || [])]
      .filter(id => nodeIds.has(id));
    if (members.length < 3) continue;
    knownKeys.add(key);
    content.push({
      label: concept.label,
      kind: 'content',
      members,
      exactCount: Math.max(concept.count || 0, members.length),
    });
    if (content.length >= MAX_CONTENT_CONCEPTS) break;
  }
  return [...tags, ...content, ...terms].slice(0, MAX_CONCEPTS);
}

type WeightedAdjacency = Map<string, { id: string; w: number }[]>;

function labelPropagation(
  ids: string[],
  adjacency: WeightedAdjacency,
  degree: Map<string, number>,
  strongOnly: boolean,
): Map<string, string> {
  const label = new Map<string, string>(ids.map(id => [id, id]));
  const order = [...ids].sort(
    (a, b) => (degree.get(b) || 0) - (degree.get(a) || 0) || (a < b ? -1 : 1),
  );
  for (let pass = 0; pass < 10; pass++) {
    let changed = 0;
    for (const id of order) {
      const votes = new Map<string, number>();
      for (const edge of adjacency.get(id) || []) {
        if (strongOnly && edge.w < 1.6) continue;
        const neighbourLabel = label.get(edge.id);
        if (neighbourLabel === undefined) continue;
        votes.set(neighbourLabel, (votes.get(neighbourLabel) || 0) + edge.w);
      }
      if (!votes.size) continue;
      let best = label.get(id) as string;
      let bestWeight = votes.get(best) || 0;
      for (const [candidate, weight] of votes) {
        if (weight > bestWeight || (weight === bestWeight && candidate < best)) {
          best = candidate;
          bestWeight = weight;
        }
      }
      if (best !== label.get(id)) { label.set(id, best); changed++; }
    }
    if (changed <= Math.max(1, ids.length * 0.005)) break;
  }
  return label;
}

function chunkMembers(memberIds: string[], degree: Map<string, number>, size: number): string[][] {
  const sorted = [...memberIds].sort(
    (a, b) => (degree.get(b) || 0) - (degree.get(a) || 0) || (a < b ? -1 : 1),
  );
  const chunks: string[][] = [];
  for (let i = 0; i < sorted.length; i += size) chunks.push(sorted.slice(i, i + size));
  return chunks;
}

// Matte violet family around the brand #534AB7 (hue ~248): neighbours in
// hue, low saturation, never neon. Rank order keeps the biggest themes
// on the most distinct hues.
const CLUSTER_HUES = [248, 272, 228, 292, 210, 262, 238, 305, 198, 282, 220, 255];

export function buildGraphLayout(
  inputNodes: GraphInputNode[],
  inputEdges: GraphInputEdge[],
  serverConcepts: GraphServerConcept[] = [],
): GraphLayout {
  const nodesById = new Map<string, GraphInputNode>();
  for (const node of inputNodes) if (!nodesById.has(node.id)) nodesById.set(node.id, node);
  const nodes = [...nodesById.values()];

  const adjacencySets = new Map<string, Set<string>>(nodes.map(n => [n.id, new Set()]));
  const weighted: WeightedAdjacency = new Map(nodes.map(n => [n.id, []]));
  const seenEdges = new Set<string>();
  for (const edge of inputEdges) {
    if (edge.from === edge.to) continue;
    if (!nodesById.has(edge.from) || !nodesById.has(edge.to)) continue;
    const key = edge.from < edge.to ? `${edge.from}|${edge.to}` : `${edge.to}|${edge.from}`;
    if (seenEdges.has(key)) continue;
    seenEdges.add(key);
    adjacencySets.get(edge.from)?.add(edge.to);
    adjacencySets.get(edge.to)?.add(edge.from);
    const w = edge.kind === 'wikilink' ? 2.5 : Math.max(0.2, (edge.score ?? 0.7) * 2);
    weighted.get(edge.from)?.push({ id: edge.to, w });
    weighted.get(edge.to)?.push({ id: edge.from, w });
  }
  const degree = new Map<string, number>(
    nodes.map(n => [n.id, adjacencySets.get(n.id)?.size || 0]),
  );
  const adjacency = new Map<string, string[]>(
    nodes.map(n => [n.id, [...(adjacencySets.get(n.id) || [])].sort()]),
  );

  const conceptDrafts = extractConcepts(nodes, serverConcepts);
  const conceptByMember = new Map<string, ConceptDraft[]>();
  for (const draft of conceptDrafts) {
    for (const memberId of draft.members) {
      let list = conceptByMember.get(memberId);
      if (!list) { list = []; conceptByMember.set(memberId, list); }
      list.push(draft);
    }
  }

  // Subject affinity: pads sharing a subject tag or a content
  // concept vote for the same community even when no semantic edge
  // links them directly (degree
  // is capped at 3 server-side, so pure edge propagation fragments a
  // theme into dozens of micro-discs). Virtual edges only steer the
  // propagation; displayed degree/adjacency stay the real edges.
  for (const draft of conceptDrafts) {
    if (draft.kind === 'term' || draft.members.length > 600) continue;
    const representative = [...draft.members].sort(
      (a, b) => (degree.get(b) || 0) - (degree.get(a) || 0) || (a < b ? -1 : 1),
    )[0];
    if (!representative) continue;
    for (const memberId of draft.members) {
      if (memberId === representative) continue;
      weighted.get(memberId)?.push({ id: representative, w: 0.55 });
      weighted.get(representative)?.push({ id: memberId, w: 0.55 });
    }
  }
  // Isolated pads with a shared subject join propagation through
  // affinity; truly isolated pads stay in the unlinked grouping.
  const affinityIds = new Set<string>();
  for (const draft of conceptDrafts) {
    if (draft.kind !== 'term') for (const id of draft.members) affinityIds.add(id);
  }

  // ── Communities ──────────────────────────────────────────────────────
  const connectedIds = nodes
    .filter(n => (degree.get(n.id) || 0) > 0 || affinityIds.has(n.id))
    .map(n => n.id);
  const isolatedIds = nodes
    .filter(n => (degree.get(n.id) || 0) === 0 && !affinityIds.has(n.id))
    .map(n => n.id);
  const labels = labelPropagation(connectedIds, weighted, degree, false);
  const communityMembers = new Map<string, string[]>();
  for (const id of connectedIds) {
    const key = labels.get(id) as string;
    let members = communityMembers.get(key);
    if (!members) { members = []; communityMembers.set(key, members); }
    members.push(id);
  }

  interface ClusterDraft {
    memberIds: string[];
    unlinked: boolean;
    forcedLabel?: string;
  }
  const drafts: ClusterDraft[] = [];
  for (const members of communityMembers.values()) {
    if (members.length <= CLUSTER_MAX) {
      drafts.push({ memberIds: members, unlinked: false });
      continue;
    }
    // Giant community: re-propagate on strong edges only, then chunk
    // whatever is still oversized. A 2,000-pad disc is the hairball
    // again, just rounder.
    const strongLabels = labelPropagation(members, weighted, degree, true);
    const sub = new Map<string, string[]>();
    for (const id of members) {
      const key = strongLabels.get(id) as string;
      let list = sub.get(key);
      if (!list) { list = []; sub.set(key, list); }
      list.push(id);
    }
    for (const subMembers of sub.values()) {
      for (const chunk of chunkMembers(subMembers, degree, CLUSTER_MAX)) {
        drafts.push({ memberIds: chunk, unlinked: false });
      }
    }
  }

  // Label propagation leaves local maxima: one theme can end as a
  // dozen neighbouring discs. Merge small clusters that share a
  // dominant subject tag (>= 50% of members) into bins of CLUSTER_MAX.
  {
    const bySubject = new Map<string, ClusterDraft[]>();
    const rest: ClusterDraft[] = [];
    for (const draft of drafts) {
      let subject: string | null = null;
      if (draft.memberIds.length < 140) {
        const counts = new Map<string, number>();
        for (const memberId of draft.memberIds) {
          for (const concept of conceptByMember.get(memberId) || []) {
            if (concept.kind !== 'term') counts.set(concept.label, (counts.get(concept.label) || 0) + 1);
          }
        }
        for (const [label, count] of counts) {
          if (count / draft.memberIds.length >= 0.5) { subject = label; break; }
        }
      }
      if (subject) {
        let list = bySubject.get(subject);
        if (!list) { list = []; bySubject.set(subject, list); }
        list.push(draft);
      } else {
        rest.push(draft);
      }
    }
    drafts.length = 0;
    drafts.push(...rest);
    for (const group of bySubject.values()) {
      if (group.length === 1) { drafts.push(group[0] as ClusterDraft); continue; }
      const sorted = [...group].sort((a, b) => b.memberIds.length - a.memberIds.length);
      let bin: string[] = [];
      for (const draft of sorted) {
        if (bin.length && bin.length + draft.memberIds.length > CLUSTER_MAX) {
          drafts.push({ memberIds: bin, unlinked: false });
          bin = [];
        }
        bin.push(...draft.memberIds);
      }
      if (bin.length) drafts.push({ memberIds: bin, unlinked: false });
    }
  }

  // Isolated pads: group by dominant shared tag when one exists (the
  // pad still belongs to a subject), otherwise plain unlinked chunks.
  const isolatedByTag = new Map<string, string[]>();
  const trulyUnlinked: string[] = [];
  for (const id of isolatedIds) {
    const tagConcept = (conceptByMember.get(id) || []).find(c => c.kind !== 'term');
    if (tagConcept) {
      let list = isolatedByTag.get(tagConcept.label);
      if (!list) { list = []; isolatedByTag.set(tagConcept.label, list); }
      list.push(id);
    } else {
      trulyUnlinked.push(id);
    }
  }
  for (const [tag, members] of isolatedByTag) {
    for (const chunk of chunkMembers(members, degree, UNLINKED_CHUNK)) {
      drafts.push({ memberIds: chunk, unlinked: true, forcedLabel: tag });
    }
  }
  for (const chunk of chunkMembers(trulyUnlinked, degree, UNLINKED_CHUNK)) {
    drafts.push({ memberIds: chunk, unlinked: true });
  }

  // ── Naming ───────────────────────────────────────────────────────────
  const nameCluster = (draft: ClusterDraft): { label: string | null; kind: GraphCluster['labelKind'] } => {
    if (draft.forcedLabel) return { label: draft.forcedLabel, kind: 'tag' };
    if (draft.unlinked) return { label: null, kind: 'unlinked' };
    const insideCounts = new Map<ConceptDraft, number>();
    for (const memberId of draft.memberIds) {
      for (const concept of conceptByMember.get(memberId) || []) {
        insideCounts.set(concept, (insideCounts.get(concept) || 0) + 1);
      }
    }
    let best: ConceptDraft | null = null;
    let bestCoverage = 0;
    for (const [concept, inside] of insideCounts) {
      const coverage = inside / draft.memberIds.length;
      if (inside >= 3 && coverage > bestCoverage) { best = concept; bestCoverage = coverage; }
    }
    if (best && bestCoverage >= 0.2) {
      return { label: best.label, kind: best.kind === 'tag' ? 'tag' : 'term' };
    }
    // Distinctive title term inside the cluster (not necessarily a
    // global concept): most frequent term, ties broken alphabetically.
    const termCounts = new Map<string, number>();
    for (const id of draft.memberIds) {
      for (const term of titleTerms(nodesById.get(id)?.label || '')) {
        termCounts.set(term, (termCounts.get(term) || 0) + 1);
      }
    }
    let bestTerm: string | null = null;
    let bestTermCount = 0;
    for (const [term, count] of termCounts) {
      if (count > bestTermCount || (count === bestTermCount && bestTerm !== null && term < bestTerm)) {
        bestTerm = term; bestTermCount = count;
      }
    }
    if (bestTerm && bestTermCount >= 3 && bestTermCount / draft.memberIds.length >= 0.15) {
      return { label: bestTerm, kind: 'term' };
    }
    const hubId = [...draft.memberIds].sort(
      (a, b) => (degree.get(b) || 0) - (degree.get(a) || 0) || (a < b ? -1 : 1),
    )[0];
    const hubLabel = (hubId && nodesById.get(hubId)?.label) || '';
    return { label: hubLabel.length > 28 ? `${hubLabel.slice(0, 27)}…` : hubLabel, kind: 'hub' };
  };

  // ── Organic force layout (Obsidian-like, bounded) ────────────────────
  // Core = pads with a real edge or a shared subject; truly unlinked
  // pads go to a peripheral annulus instead of polluting the centre.
  const coreDrafts = drafts.filter(d => !d.unlinked);
  const orphanDrafts = drafts.filter(d => d.unlinked);
  const sized = [...coreDrafts, ...orphanDrafts]
    .map(draft => ({ draft }))
    .sort((a, b) =>
      Number(a.draft.unlinked) - Number(b.draft.unlinked) ||
      b.draft.memberIds.length - a.draft.memberIds.length);

  const GOLDEN = Math.PI * (3 - Math.sqrt(5));
  const coreIds: string[] = [];
  const clusterIndexOf = new Map<string, number>();
  sized.forEach(({ draft }, rank) => {
    if (draft.unlinked) return;
    for (const id of draft.memberIds) { coreIds.push(id); clusterIndexOf.set(id, rank); }
  });
  const coreIndex = new Map<string, number>(coreIds.map((id, i) => [id, i]));
  const nCore = coreIds.length;
  const px = new Float64Array(nCore);
  const py = new Float64Array(nCore);

  // Seed: community centres on a golden spiral (largest near centre),
  // members by phyllotaxis inside. Organic outline from the start,
  // and the relaxation below only has to untangle, not to invent.
  {
    let cumulative = 0;
    let rank = 0;
    for (const { draft } of sized) {
      if (draft.unlinked) continue;
      // Deterministic radial jitter: a perfect spiral reads as a
      // target, real libraries have an irregular outline.
      const jitter = 0.86 + ((Math.sin(rank * 127.1) * 43758.5453) % 1 + 1) % 1 * 0.3;
      const centreR = NODE_SPACING * 1.72 * Math.sqrt(cumulative + draft.memberIds.length / 2) * jitter;
      const centreA = rank * GOLDEN;
      const cx = Math.cos(centreA) * centreR;
      const cy = Math.sin(centreA) * centreR;
      const ordered = [...draft.memberIds].sort(
        (a, b) => (degree.get(b) || 0) - (degree.get(a) || 0) || (a < b ? -1 : 1),
      );
      ordered.forEach((id, i) => {
        const idx = coreIndex.get(id) as number;
        const angle = i * GOLDEN;
        const dist = NODE_SPACING * Math.sqrt(i + 0.5);
        px[idx] = cx + Math.cos(angle) * dist;
        py[idx] = cy + Math.sin(angle) * dist;
      });
      cumulative += draft.memberIds.length;
      rank++;
    }
  }

  // Springs: real edges + capped concept affinity (member -> the
  // concept's most-connected member, long rest length, weak pull).
  interface Spring { a: number; b: number; rest: number; k: number }
  const springs: Spring[] = [];
  for (const edge of inputEdges) {
    const a = coreIndex.get(edge.from);
    const b = coreIndex.get(edge.to);
    if (a === undefined || b === undefined || a === b) continue;
    springs.push(edge.kind === 'wikilink'
      ? { a, b, rest: 42, k: 0.11 }
      : { a, b, rest: 56, k: 0.085 });
  }
  for (const draft of conceptDrafts) {
    if (draft.kind === 'term' || draft.members.length > 600) continue;
    const members = draft.members.filter(id => coreIndex.has(id));
    if (members.length < 3) continue;
    const representative = [...members].sort(
      (a, b) => (degree.get(b) || 0) - (degree.get(a) || 0) || (a < b ? -1 : 1),
    )[0] as string;
    const repIdx = coreIndex.get(representative) as number;
    for (const memberId of members.slice(0, CONCEPT_MEMBERS_CAP)) {
      if (memberId === representative) continue;
      springs.push({ a: coreIndex.get(memberId) as number, b: repIdx, rest: 150, k: 0.004 });
    }
  }

  // Capped relaxation. Repulsion through a spatial grid (cutoff =
  // cell size), velocity damping, cooling alpha. Deterministic order
  // everywhere: same library, same map, spatial memory survives.
  if (nCore > 1) {
    const iterations = nCore <= 800 ? 150 : nCore <= 3000 ? 105 : 72;
    const vx = new Float64Array(nCore);
    const vy = new Float64Array(nCore);
    const CELL = 56;
    const REPULSION = 1600;
    // Cluster centroids for weak cohesion, refreshed periodically.
    const centroidX = new Float64Array(sized.length);
    const centroidY = new Float64Array(sized.length);
    const refreshCentroids = () => {
      const counts = new Float64Array(sized.length);
      centroidX.fill(0); centroidY.fill(0);
      for (let i = 0; i < nCore; i++) {
        const rank = clusterIndexOf.get(coreIds[i] as string) as number;
        centroidX[rank] = (centroidX[rank] as number) + (px[i] as number);
        centroidY[rank] = (centroidY[rank] as number) + (py[i] as number);
        counts[rank] = (counts[rank] as number) + 1;
      }
      for (let r = 0; r < sized.length; r++) {
        if (counts[r]) { centroidX[r] = (centroidX[r] as number) / (counts[r] as number); centroidY[r] = (centroidY[r] as number) / (counts[r] as number); }
      }
    };
    refreshCentroids();
    for (let iter = 0; iter < iterations; iter++) {
      const alpha = 1 - (iter / iterations) * 0.92;
      if (iter > 0 && iter % 25 === 0) refreshCentroids();
      const grid = new Map<number, number[]>();
      for (let i = 0; i < nCore; i++) {
        const key = (Math.floor((px[i] as number) / CELL) + 512) * 1024 + Math.floor((py[i] as number) / CELL) + 512;
        const cell = grid.get(key);
        if (cell) cell.push(i); else grid.set(key, [i]);
      }
      for (let i = 0; i < nCore; i++) {
        const gx = Math.floor((px[i] as number) / CELL);
        const gy = Math.floor((py[i] as number) / CELL);
        let fx = 0;
        let fy = 0;
        for (let cx = gx - 1; cx <= gx + 1; cx++) {
          for (let cy = gy - 1; cy <= gy + 1; cy++) {
            const cell = grid.get((cx + 512) * 1024 + cy + 512);
            if (!cell) continue;
            for (const j of cell) {
              if (j <= i) continue;
              let dx = (px[i] as number) - (px[j] as number);
              let dy = (py[i] as number) - (py[j] as number);
              let d2 = dx * dx + dy * dy;
              if (d2 > CELL * CELL) continue;
              if (d2 < 0.01) { dx = (i % 7) - 3 || 1; dy = (j % 5) - 2 || 1; d2 = dx * dx + dy * dy; }
              const d = Math.sqrt(d2);
              const f = (REPULSION * (1 / Math.max(d, 5) - 1 / CELL)) / d;
              fx += dx * f; fy += dy * f;
              vx[j] = (vx[j] as number) - dx * f * alpha;
              vy[j] = (vy[j] as number) - dy * f * alpha;
            }
          }
        }
        vx[i] = (vx[i] as number) + fx * alpha;
        vy[i] = (vy[i] as number) + fy * alpha;
      }
      for (const spring of springs) {
        const dx = (px[spring.b] as number) - (px[spring.a] as number);
        const dy = (py[spring.b] as number) - (py[spring.a] as number);
        const d = Math.max(1, Math.hypot(dx, dy));
        const f = ((d - spring.rest) * spring.k * alpha) / d;
        vx[spring.a] = (vx[spring.a] as number) + dx * f;
        vy[spring.a] = (vy[spring.a] as number) + dy * f;
        vx[spring.b] = (vx[spring.b] as number) - dx * f;
        vy[spring.b] = (vy[spring.b] as number) - dy * f;
      }
      const maxStep = 26 * alpha + 2;
      for (let i = 0; i < nCore; i++) {
        const rank = clusterIndexOf.get(coreIds[i] as string) as number;
        // Weak gravity + community cohesion: shape, not cages.
        vx[i] = ((vx[i] as number) - (px[i] as number) * 0.0012 * alpha
          + ((centroidX[rank] as number) - (px[i] as number)) * 0.0006 * alpha) * 0.82;
        vy[i] = ((vy[i] as number) - (py[i] as number) * 0.0012 * alpha
          + ((centroidY[rank] as number) - (py[i] as number)) * 0.0006 * alpha) * 0.82;
        const step = Math.hypot(vx[i] as number, vy[i] as number);
        if (step > maxStep) {
          vx[i] = (vx[i] as number) * (maxStep / step);
          vy[i] = (vy[i] as number) * (maxStep / step);
        }
        px[i] = (px[i] as number) + (vx[i] as number);
        py[i] = (py[i] as number) + (vy[i] as number);
      }
    }
  }

  // Orphans: peripheral annulus, uniform density, golden angle.
  const orphanIds = orphanDrafts.flatMap(d => d.memberIds);
  // Annulus hugs the real core (97th percentile radius), no empty moat.
  const coreRadii = Array.from({ length: nCore }, (_, i) =>
    Math.hypot(px[i] as number, py[i] as number)).sort((a, b) => a - b);
  const coreRadius = Math.max(160,
    coreRadii[Math.floor(coreRadii.length * 0.97)] || NODE_SPACING * Math.sqrt(Math.max(1, nCore)));
  const orphanPos = new Map<string, { x: number; y: number }>();
  [...orphanIds].sort().forEach((id, i) => {
    const angle = i * GOLDEN;
    const wobble = 1 + 0.07 * Math.sin(angle * 3 + 1.7) + 0.045 * Math.sin(angle * 7 + 0.4);
    const r = Math.sqrt((coreRadius + 34) ** 2 + i * 300) * wobble;
    orphanPos.set(id, { x: Math.cos(angle) * r, y: Math.sin(angle) * r });
  });

  const clusters: GraphCluster[] = [];
  const placedNodes: PlacedNode[] = [];
  sized.forEach(({ draft }, rank) => {
    const { label, kind } = nameCluster(draft);
    const clusterId = `cluster-${rank}`;
    let sx = 0;
    let sy = 0;
    const members: PlacedNode[] = [];
    for (const id of draft.memberIds) {
      const node = nodesById.get(id) as GraphInputNode;
      const idx = coreIndex.get(id);
      const pos = idx !== undefined
        ? { x: px[idx] as number, y: py[idx] as number }
        : orphanPos.get(id) || { x: 0, y: 0 };
      const placed: PlacedNode = {
        ...node, tags: node.tags || [], x: pos.x, y: pos.y,
        degree: degree.get(id) || 0, clusterId,
      };
      members.push(placed);
      placedNodes.push(placed);
      sx += pos.x; sy += pos.y;
    }
    const count = Math.max(1, draft.memberIds.length);
    let cx = sx / count;
    let cy = sy / count;
    if (draft.unlinked && !draft.forcedLabel) {
      // Annulus members surround the core: their centroid is the
      // centre, useless as a label anchor. Park it at the top.
      cx = 0; cy = -(coreRadius + 30);
    }
    const distances = members
      .map(m => Math.hypot(m.x - cx, m.y - cy))
      .sort((a, b) => a - b);
    const radius = draft.unlinked
      ? 70
      : Math.max(34, (distances[Math.floor(distances.length * 0.85)] || 34) + 26);
    clusters.push({
      id: clusterId, label, labelKind: kind,
      count: draft.memberIds.length, cx, cy, radius,
      hue: CLUSTER_HUES[rank % CLUSTER_HUES.length] as number,
      memberIds: draft.memberIds,
    });
  });

  // Oversized themes split into several clusters with the same name;
  // suffix repeats so the map does not show three identical pills.
  {
    const seen = new Map<string, number>();
    for (const cluster of clusters) {
      if (!cluster.label) continue;
      const occurrence = (seen.get(cluster.label) || 0) + 1;
      seen.set(cluster.label, occurrence);
      if (occurrence > 1) cluster.label = `${cluster.label} (${occurrence})`;
    }
  }

  const byId = new Map<string, PlacedNode>(placedNodes.map(n => [n.id, n]));

  // Concepts sit at the centroid of their (placed) members: a cuisine
  // concept literally lands in the middle of the dishes it connects.
  const concepts: GraphConcept[] = conceptDrafts.map((draft, i) => {
    let sx = 0;
    let sy = 0;
    let counted = 0;
    for (const memberId of draft.members) {
      const placed = byId.get(memberId);
      if (!placed) continue;
      sx += placed.x; sy += placed.y; counted++;
    }
    return {
      id: `concept-${draft.kind}-${i}`,
      label: draft.label,
      kind: draft.kind,
      count: draft.exactCount ?? draft.members.length,
      x: counted ? sx / counted : 0,
      y: counted ? sy / counted : 0,
      memberIds: draft.members.slice(0, CONCEPT_MEMBERS_CAP),
    };
  });

  let bounds = { minX: -400, minY: -300, maxX: 400, maxY: 300 };
  if (placedNodes.length) {
    bounds = {
      minX: Math.min(...placedNodes.map(n => n.x)) - 60,
      minY: Math.min(...placedNodes.map(n => n.y)) - 60,
      maxX: Math.max(...placedNodes.map(n => n.x)) + 60,
      maxY: Math.max(...placedNodes.map(n => n.y)) + 60,
    };
  }

  return { nodes: placedNodes, byId, clusters, concepts, adjacency, bounds };
}
