// Deterministic, bounded layout for the knowledge graph (2026-12-19).
//
// The previous view seeded every pad at random inside a small box and ran
// a 5 s force simulation: at 5,320 pads that is a hairball with every
// label drawn, whatever the zoom. This module replaces physics with a
// one-shot O(n + e) layout that can be unit-tested and benchmarked:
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
export const NODE_SPACING = 26;
export const MIN_SCALE = 0.02;
export const MAX_SCALE = 8;

export function clampScale(scale: number): number {
  return Math.max(MIN_SCALE, Math.min(MAX_SCALE, scale));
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

  // ── Packing cluster discs ────────────────────────────────────────────
  const sized = drafts
    .map(draft => ({
      draft,
      radius: NODE_SPACING * Math.sqrt(Math.max(1, draft.memberIds.length)) + 34,
    }))
    .sort((a, b) => b.radius - a.radius || b.draft.memberIds.length - a.draft.memberIds.length);

  const GOLDEN = Math.PI * (3 - Math.sqrt(5));
  // Shelf packing: largest discs first, left to right in rows whose
  // width targets a roughly square atlas. O(clusters), deterministic,
  // no overlap search — the spiral+collision version cost seconds at
  // 500 discs for a prettier outline nobody reads.
  const totalDiscArea = sized.reduce((sum, d) => sum + Math.PI * (d.radius + 14) ** 2, 0);
  const rowWidth = Math.max(900, Math.sqrt(totalDiscArea) * 1.5);
  const discCenters: { cx: number; cy: number; radius: number }[] = [];
  {
    let x = 0;
    let y = 0;
    let rowHeight = 0;
    for (const { radius } of sized) {
      const diameter = radius * 2 + 28;
      if (x > 0 && x + diameter > rowWidth) {
        x = 0;
        y += rowHeight;
        rowHeight = 0;
      }
      discCenters.push({ cx: x + radius + 14, cy: y + radius + 14, radius });
      x += diameter;
      rowHeight = Math.max(rowHeight, diameter);
    }
    const offsetX = rowWidth / 2;
    const offsetY = (y + rowHeight) / 2;
    for (const disc of discCenters) { disc.cx -= offsetX; disc.cy -= offsetY; }
  }
  const placedDiscs = discCenters;

  const clusters: GraphCluster[] = [];
  const placedNodes: PlacedNode[] = [];
  sized.forEach(({ draft, radius }, rank) => {
    const disc = placedDiscs[rank] as { cx: number; cy: number; radius: number };
    const cx = disc.cx;
    const cy = disc.cy;

    const { label, kind } = nameCluster(draft);
    const clusterId = `cluster-${rank}`;
    clusters.push({
      id: clusterId,
      label,
      labelKind: kind,
      count: draft.memberIds.length,
      cx, cy, radius,
      hue: CLUSTER_HUES[rank % CLUSTER_HUES.length] as number,
      memberIds: draft.memberIds,
    });

    const ordered = [...draft.memberIds].sort(
      (a, b) => (degree.get(b) || 0) - (degree.get(a) || 0) || (a < b ? -1 : 1),
    );
    ordered.forEach((id, i) => {
      const node = nodesById.get(id) as GraphInputNode;
      const angle = i * GOLDEN;
      const dist = NODE_SPACING * Math.sqrt(i + 0.5);
      placedNodes.push({
        ...node,
        tags: node.tags || [],
        x: cx + Math.cos(angle) * dist,
        y: cy + Math.sin(angle) * dist,
        degree: degree.get(id) || 0,
        clusterId,
      });
    });
  });

  // Oversized themes split into several discs with the same name;
  // suffix repeats so the atlas does not show three identical pills.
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
  if (placedDiscs.length) {
    bounds = {
      minX: Math.min(...placedDiscs.map(d => d.cx - d.radius)),
      minY: Math.min(...placedDiscs.map(d => d.cy - d.radius)),
      maxX: Math.max(...placedDiscs.map(d => d.cx + d.radius)),
      maxY: Math.max(...placedDiscs.map(d => d.cy + d.radius)),
    };
  }

  return { nodes: placedNodes, byId, clusters, concepts, adjacency, bounds };
}
