import React, { useEffect, useRef, useState, useCallback, useMemo } from 'react';
import { X, Network, Search, SlidersHorizontal, Plus, Minus, Maximize, ArrowUpRight, Route, Pin } from 'lucide-react';
import { Trans, useTranslation } from 'react-i18next';
import { searchRag } from '../lib/rag';
import { api, apiV1 } from '../api/client';
import { useWorkspaceScope } from '../hooks/useWorkspaceScope';
import { withWorkspaceScope } from '../lib/workspaceScope';
import {
  buildGraphLayout, clampScale, nodeRadius,
  type GraphCluster, type GraphConcept, type GraphLayout, type GraphServerConcept, type PlacedNode,
} from '../lib/graphLayout';
import { applyGraphPins, graphPinsPath, type GraphPin } from '../lib/graphPins';
import { shortestPath } from '../lib/graphPath';
import { orderGraphThemes, type GraphPinnedTheme } from '../lib/graphThemePins';
import './GraphView.scss';

// Obsidian-like graph (2026-12-20): bounded deterministic force layout
// (lib/graphLayout.ts), thin edges always visible, node size by degree,
// hub/concept/theme labels from the opening fit with collision control,
// orphans on the periphery (toggleable), free zoom-out. This component
// owns rendering, gestures (pan / pinch / wheel / buttons / node drag
// with the mouse) and the existing controls (search, timeline, groups).
//
// 3D was evaluated and rejected for this surface: at 5k+ pads it adds
// occlusion and label projection problems, loses spatial memory on
// rotation, and costs a WebGL bundle + mobile GPU budget, while the
// actual complaint was legibility (clusters, concepts, labels, zoom).
// A bounded 3D exploration for small focused subgraphs is tracked as
// a Gitea issue instead of shipping a gadget.

interface GraphEdge { from: string; to: string; kind?: 'wikilink' | 'semantic'; score?: number; }

// Themes-first level (#343 tranche 3): past the node cap the server
// sends bounded theme aggregates instead of nodes; one theme's pads
// load on demand.
interface GraphTheme { id: string; kind: 'tag' | 'term'; label: string; count: number; pinned?: boolean; }
interface GraphThemesOverview {
  total: number; unthemed: number; themes: GraphTheme[];
  pinnedThemes: GraphPinnedTheme[];
}

interface Props {
  onClose: () => void;
  onSelectPad: (id: string) => void;
}

const BRAND_VIOLET = '#534AB7';
const MAX_LABELS_PER_FRAME = 90;

function themeVar(name: string, fallback: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}

const TYPE_LABEL_KEYS: Record<string, string> = {
  canvas: 'command.typeCanvas', document: 'command.typeDocument', kanban: 'command.typeKanban',
  gantt: 'command.typeGantt', latex: 'command.typeLatex', database: 'command.typeDatabase',
};

interface ColorGroup { id: string; query: string; color: string; }
// Matte palette around the brand violet; colour groups are user paint,
// kept distinguishable without neon.
const GROUP_COLOR_PALETTE = ['#534AB7', '#8A5BA6', '#4A7A96', '#5B8A72', '#A66A4A', '#96784A', '#6A6FA8', '#8A4A5E'];
const SEMANTIC_MIN_SCORE = 0.55;
const GROUP_PRESETS_KEY = 'alcove-graph-group-presets';

type Focus =
  | { kind: 'pad'; id: string }
  | { kind: 'concept'; id: string }
  | { kind: 'cluster'; id: string }
  | null;

const GraphView: React.FC<Props> = ({ onClose, onSelectPad }) => {
  const { t, i18n } = useTranslation();
  const workspaceScope = useWorkspaceScope();
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const layoutRef = useRef<GraphLayout | null>(null);
  const edgesRef = useRef<GraphEdge[]>([]);
  const transformRef = useRef({ x: 0, y: 0, scale: 0.3 });
  const fitScaleRef = useRef(0.3);
  const pointersRef = useRef(new Map<number, { x: number; y: number }>());
  const gestureRef = useRef<{
    mode: 'pan' | 'pinch' | 'node';
    nodeId?: string | undefined;
    startX: number; startY: number; panX: number; panY: number;
    pinchDist: number; pinchScale: number; midX: number; midY: number;
    moved: boolean;
  } | null>(null);
  const [tooltip, setTooltip] = useState<{ x: number; y: number; label: string } | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [graphStats, setGraphStats] = useState({ nodes: 0, edges: 0, clusters: 0, concepts: 0, truncated: false });
  const [themesOverview, setThemesOverview] = useState<GraphThemesOverview | null>(null);
  const [activeTheme, setActiveTheme] = useState<GraphTheme | null>(null);
  const loadSeqRef = useRef(0);
  const hoveredRef = useRef<string | null>(null);
  const interactedRef = useRef(false); // pad id, concept id or cluster id
  const [focus, setFocus] = useState<Focus>(null);
  const focusRef = useRef<Focus>(null);
  const [layoutVersion, setLayoutVersion] = useState(0);
  // Pinned positions (#343): pads dragged by hand keep their place
  // across reloads/devices. pinnedRef mirrors pinnedIds for draw().
  const [pinnedIds, setPinnedIds] = useState<Set<string>>(new Set());
  const pinnedRef = useRef<Set<string>>(new Set());
  const dirtyPinsRef = useRef(new Map<string, GraphPin>());
  const pinSaveTimerRef = useRef<number | null>(null);
  // Which map the pins belong to: null = whole library, otherwise the
  // theme drill-down id ("tag:x" / "term:x"), its own coordinates.
  const pinsThemeRef = useRef<string | null>(null);
  const scopeRef = useRef(workspaceScope);
  scopeRef.current = workspaceScope;
  const rawGraphRef = useRef<{
    nodes: PlacedNode[]; edges: GraphEdge[]; concepts: GraphServerConcept[];
  } | null>(null);

  const [search, setSearch] = useState('');
  // Chemin entre deux notes : mode dédié, clic (ou recherche) sur la
  // note de départ puis d'arrivée, plus court chemin surligné.
  const [pathMode, setPathMode] = useState(false);
  const pathModeRef = useRef(false);
  const [pathFrom, setPathFrom] = useState<string | null>(null);
  const [pathTo, setPathTo] = useState<string | null>(null);
  const [pathIds, setPathIds] = useState<string[] | null>(null);
  const pathIdsRef = useRef<Set<string>>(new Set());
  const pathEdgesRef = useRef<Set<string>>(new Set());
  useEffect(() => { pathModeRef.current = pathMode; }, [pathMode]);
  const searchRef = useRef('');
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchActiveIndex, setSearchActiveIndex] = useState(0);
  const [showUnconnected, setShowUnconnected] = useState(true);
  const showUnconnectedRef = useRef(true);
  const [showControls, setShowControls] = useState(false);
  const [showConcepts, setShowConcepts] = useState(true);
  const showConceptsRef = useRef(true);
  const [showClusters, setShowClusters] = useState(true);
  const showClustersRef = useRef(true);
  const [showSemantic, setShowSemantic] = useState(true);
  const showSemanticRef = useRef(true);
  const [dataRange, setDataRange] = useState<[number, number]>([0, 1]);
  const [timelineRange, setTimelineRange] = useState<[number, number]>([0, 1]);
  const timelineRangeRef = useRef<[number, number]>([0, 1]);
  const [groups, setGroups] = useState<ColorGroup[]>([]);
  const groupsRef = useRef<ColorGroup[]>([]);
  const groupMatchSetsRef = useRef<Record<string, Set<string>>>({});
  const groupReqIdRef = useRef<Record<string, number>>({});
  const [groupErrors, setGroupErrors] = useState<Record<string, string>>({});
  const [presets, setPresets] = useState<Record<string, ColorGroup[]>>(() => {
    try { return JSON.parse(localStorage.getItem(GROUP_PRESETS_KEY) || '{}'); }
    catch { return {}; }
  });
  const [selectedPreset, setSelectedPreset] = useState('');
  const [newPresetName, setNewPresetName] = useState('');
  const [showPresetInput, setShowPresetInput] = useState(false);

  const drawRef = useRef<(() => void) | null>(null);
  const requestDraw = useCallback(() => { drawRef.current?.(); }, []);
  const pickPathNode = useCallback((id: string) => {
    setPathFrom(prevFrom => {
      if (!prevFrom || (prevFrom && pathTo)) {
        setPathTo(null); setPathIds(null);
        pathIdsRef.current = new Set([id]); pathEdgesRef.current = new Set();
        requestDraw();
        return id;
      }
      if (id === prevFrom) return prevFrom;
      setPathTo(id);
      const layout = layoutRef.current;
      const path = layout ? shortestPath(layout.adjacency, prevFrom, id) : null;
      setPathIds(path);
      pathIdsRef.current = new Set(path ?? [prevFrom, id]);
      pathEdgesRef.current = new Set((path ?? []).slice(1).map((n, i) => [path![i], n].sort().join('|')));
      requestDraw();
      return prevFrom;
    });
  }, [pathTo, requestDraw]);

  useEffect(() => { searchRef.current = search; requestDraw(); }, [search, requestDraw]);
  useEffect(() => { showUnconnectedRef.current = showUnconnected; requestDraw(); }, [showUnconnected, requestDraw]);
  useEffect(() => { showConceptsRef.current = showConcepts; requestDraw(); }, [showConcepts, requestDraw]);
  useEffect(() => { showClustersRef.current = showClusters; requestDraw(); }, [showClusters, requestDraw]);
  useEffect(() => { showSemanticRef.current = showSemantic; requestDraw(); }, [showSemantic, requestDraw]);
  useEffect(() => { timelineRangeRef.current = timelineRange; requestDraw(); }, [timelineRange, requestDraw]);
  useEffect(() => { groupsRef.current = groups; requestDraw(); }, [groups, requestDraw]);
  useEffect(() => { focusRef.current = focus; requestDraw(); }, [focus, requestDraw]);

  // Async colour-group queries (~semantic / content), unchanged behaviour.
  useEffect(() => {
    const timers = groups.map(g => {
      const raw = g.query.trim();
      if (!raw || raw.toLowerCase().startsWith('tag:')) return null;
      if (raw.length < 2 && !raw.startsWith('~')) return null;
      return window.setTimeout(async () => {
        const reqId = (groupReqIdRef.current[g.id] || 0) + 1;
        groupReqIdRef.current[g.id] = reqId;
        try {
          let ids: string[];
          if (raw.startsWith('~')) {
            const q = raw.slice(1).trim();
            if (q.length < 2) return;
            const matches = await searchRag(q, 40, { workspaceId: workspaceScope });
            ids = matches.filter(m => m.score >= SEMANTIC_MIN_SCORE).map(m => m.pad_id);
          } else {
            const results = await apiV1.search(raw, 50, workspaceScope);
            ids = results.map(m => m.pad_id);
          }
          if (groupReqIdRef.current[g.id] !== reqId) return;
          groupMatchSetsRef.current = { ...groupMatchSetsRef.current, [g.id]: new Set(ids) };
          setGroupErrors(prev => { if (!(g.id in prev)) return prev; const { [g.id]: _drop, ...rest } = prev; return rest; });
          requestDraw();
        } catch {
          if (groupReqIdRef.current[g.id] !== reqId) return;
          setGroupErrors(prev => ({
            ...prev,
            [g.id]: raw.startsWith('~') ? t('graph.ollamaUnavailable') : t('graph.searchUnavailable'),
          }));
        }
      }, 400);
    });
    return () => timers.forEach(timer => { if (timer) clearTimeout(timer); });
  }, [groups, requestDraw, workspaceScope, t]);

  const addGroup = useCallback(() => {
    setGroups(gs => [...gs, {
      id: Math.random().toString(36).slice(2),
      query: '',
      color: GROUP_COLOR_PALETTE[gs.length % GROUP_COLOR_PALETTE.length] ?? BRAND_VIOLET,
    }]);
  }, []);
  const updateGroup = useCallback((id: string, patch: Partial<ColorGroup>) => {
    setGroups(gs => gs.map(g => (g.id === id ? { ...g, ...patch } : g)));
  }, []);
  const removeGroup = useCallback((id: string) => {
    setGroups(gs => gs.filter(g => g.id !== id));
  }, []);
  const loadPreset = useCallback((name: string) => {
    setSelectedPreset(name);
    if (presets[name]) setGroups(presets[name]);
  }, [presets]);
  const savePreset = useCallback(() => {
    const name = newPresetName.trim();
    if (!name) return;
    const updated = { ...presets, [name]: groups };
    setPresets(updated);
    localStorage.setItem(GROUP_PRESETS_KEY, JSON.stringify(updated));
    setSelectedPreset(name);
    setNewPresetName('');
    setShowPresetInput(false);
  }, [newPresetName, presets, groups]);
  const deletePreset = useCallback((name: string) => {
    setPresets(prev => {
      const { [name]: _drop, ...rest } = prev;
      localStorage.setItem(GROUP_PRESETS_KEY, JSON.stringify(rest));
      return rest;
    });
    setSelectedPreset(prev => (prev === name ? '' : prev));
  }, []);

  // Debounced pin persistence: dragging several pads in a row sends
  // one bounded batch. A failed save keeps the dirty pins for the
  // next attempt and never breaks the graph itself.
  const flushPins = useCallback(() => {
    if (pinSaveTimerRef.current) {
      window.clearTimeout(pinSaveTimerRef.current);
      pinSaveTimerRef.current = null;
    }
    const batch = [...dirtyPinsRef.current.values()];
    if (!batch.length) return;
    // Capture the map now: switching views must not save these
    // coordinates into another map's scope.
    const themeId = pinsThemeRef.current;
    api.put(withWorkspaceScope(graphPinsPath(themeId), scopeRef.current), {
      body: { pins: batch },
    }).then(() => {
      for (const pin of batch) {
        const current = dirtyPinsRef.current.get(pin.pad_id);
        if (current && current.x === pin.x && current.y === pin.y) {
          dirtyPinsRef.current.delete(pin.pad_id);
        }
      }
    }).catch(() => { /* kept dirty; next drag/unmount retries */ });
  }, []);
  const schedulePinSave = useCallback(() => {
    if (pinSaveTimerRef.current) window.clearTimeout(pinSaveTimerRef.current);
    pinSaveTimerRef.current = window.setTimeout(flushPins, 800);
  }, [flushPins]);
  useEffect(() => () => { flushPins(); }, [flushPins]);

  const rebuildLayout = useCallback((pins: GraphPin[]) => {
    const raw = rawGraphRef.current;
    if (!raw) return;
    const layout = buildGraphLayout(raw.nodes, raw.edges, raw.concepts);
    const placed = applyGraphPins(layout, pins);
    layoutRef.current = layout;
    pinnedRef.current = placed;
    setPinnedIds(placed);
    setLayoutVersion(v => v + 1);
    requestDraw();
  }, [requestDraw]);

  const unpinPad = useCallback((padId: string) => {
    dirtyPinsRef.current.delete(padId);
    const remaining = [...pinnedRef.current]
      .filter(id => id !== padId)
      .map(id => {
        const n = layoutRef.current?.byId.get(id);
        return n ? { pad_id: id, x: n.x, y: n.y } : null;
      })
      .filter((pin): pin is GraphPin => pin !== null);
    rebuildLayout(remaining);
    const themeId = pinsThemeRef.current;
    const sep = themeId ? `?theme=${encodeURIComponent(themeId)}` : '';
    api.delete(withWorkspaceScope(
      `/api/pad/graph/pins/${encodeURIComponent(padId)}${sep}`,
      scopeRef.current,
    )).catch(() => { /* local state already updated; server retries next load */ });
  }, [rebuildLayout]);

  const resetPins = useCallback(() => {
    dirtyPinsRef.current.clear();
    rebuildLayout([]);
    api.delete(withWorkspaceScope(
      graphPinsPath(pinsThemeRef.current), scopeRef.current,
    )).catch(() => { /* pins reappear next load if the reset failed */ });
  }, [rebuildLayout]);

  // Theme pins (#343): a pinned theme keeps its place at the top of
  // the themes panel, in pin order, across reloads/devices. The
  // server is the source of truth; local state only mirrors the
  // confirmed answer, and a failure is said out loud.
  const [themePinError, setThemePinError] = useState('');
  const toggleThemePin = useCallback(async (
    theme: GraphTheme, pinned: boolean,
  ) => {
    setThemePinError('');
    try {
      if (pinned) {
        await api.delete(withWorkspaceScope(
          `/api/pad/graph/theme-pins?kind=${encodeURIComponent(theme.kind)}`
          + `&label=${encodeURIComponent(theme.label)}`,
          scopeRef.current,
        ));
        setThemesOverview(prev => prev ? {
          ...prev,
          pinnedThemes: prev.pinnedThemes.filter(p => p.id !== theme.id),
        } : prev);
        setActiveTheme(prev => prev && prev.id === theme.id
          ? { ...prev, pinned: false } : prev);
      } else {
        const res = await api.post<{ pinned: boolean; position: number }>(
          withWorkspaceScope('/api/pad/graph/theme-pins', scopeRef.current),
          { body: { kind: theme.kind, label: theme.label } },
        );
        setThemesOverview(prev => prev ? {
          ...prev,
          pinnedThemes: [
            ...prev.pinnedThemes.filter(p => p.id !== theme.id),
            {
              id: theme.id, kind: theme.kind, label: theme.label,
              count: theme.count, position: res.position, available: true,
            },
          ],
        } : prev);
        setActiveTheme(prev => prev && prev.id === theme.id
          ? { ...prev, pinned: true } : prev);
      }
    } catch {
      setThemePinError(t('graph.themePinError'));
    }
  }, [t]);

  const fitView = useCallback(() => {
    const canvas = canvasRef.current;
    const layout = layoutRef.current;
    if (!canvas || !layout) return;
    const { bounds } = layout;
    const width = canvas.clientWidth || 800;
    const height = canvas.clientHeight || 600;
    const scale = clampScale(Math.min(
      width / Math.max(1, bounds.maxX - bounds.minX),
      height / Math.max(1, bounds.maxY - bounds.minY),
    ) * 0.96);
    fitScaleRef.current = scale;
    transformRef.current = {
      scale,
      x: width / 2 - ((bounds.minX + bounds.maxX) / 2) * scale,
      y: height / 2 - ((bounds.minY + bounds.maxY) / 2) * scale,
    };
    requestDraw();
  }, [requestDraw]);

  const centerOn = useCallback((wx: number, wy: number, minScale?: number) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const t = transformRef.current;
    if (minScale) t.scale = clampScale(Math.max(t.scale, minScale));
    t.x = canvas.clientWidth / 2 - wx * t.scale;
    t.y = canvas.clientHeight / 2 - wy * t.scale;
    requestDraw();
  }, [requestDraw]);

  const zoomBy = useCallback((factor: number) => {
    interactedRef.current = true;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const t = transformRef.current;
    const cx = canvas.clientWidth / 2;
    const cy = canvas.clientHeight / 2;
    const newScale = clampScale(t.scale * factor);
    t.x = cx - (cx - t.x) * (newScale / t.scale);
    t.y = cy - (cy - t.y) * (newScale / t.scale);
    t.scale = newScale;
    requestDraw();
  }, [requestDraw]);

  // ── Draw ────────────────────────────────────────────────────────────────
  // Screen-space rendering with viewport culling and a hard label
  // budget. Draw-on-demand only: no animation loop, no physics.
  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    const layout = layoutRef.current;
    if (!canvas || !layout) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const { x: tx, y: ty, scale } = transformRef.current;
    const sx = (wx: number) => wx * scale + tx;
    const sy = (wy: number) => wy * scale + ty;
    const inView = (px: number, py: number, margin: number) =>
      px >= -margin && px <= width + margin && py >= -margin && py <= height + margin;

    const textRgb = themeVar('--ap-text0-rgb', '205,214,244');
    const text0 = themeVar('--ap-text0', '#cdd6f4');
    const text2 = themeVar('--ap-text2', '#a6adc8');
    const accent = themeVar('--ap-accent', BRAND_VIOLET);
    const bg0 = themeVar('--ap-bg0', '#11111b');

    ctx.fillStyle = themeVar('--ap-sidebar-bg', bg0);
    ctx.fillRect(0, 0, width, height);

    const search = searchRef.current.trim().toLowerCase();
    const showUnconnected = showUnconnectedRef.current;
    const [tMin, tMax] = timelineRangeRef.current;
    const groupsNow = groupsRef.current;
    const currentFocus = focusRef.current;
    const hovered = hoveredRef.current;

    const isVisible = (n: PlacedNode): boolean => {
      if (!showUnconnected && n.degree === 0) return false;
      if (n.created_at) {
        const ts = new Date(n.created_at).getTime();
        if (ts < tMin || ts > tMax) return false;
      }
      return true;
    };
    const isMatch = (n: PlacedNode): boolean =>
      !search || n.label.toLowerCase().includes(search) ||
      (n.tags || []).some(tag => tag.toLowerCase().includes(search));
    const nodeMatchesGroup = (n: PlacedNode, g: ColorGroup): boolean => {
      const raw = g.query.trim();
      if (!raw) return false;
      const lower = raw.toLowerCase();
      if (lower.startsWith('tag:')) {
        const tagQuery = lower.slice(4).trim();
        return !!tagQuery && (n.tags || []).some(tag => tag.toLowerCase().includes(tagQuery));
      }
      if (raw.startsWith('~')) return groupMatchSetsRef.current[g.id]?.has(n.id) ?? false;
      if (n.label.toLowerCase().includes(lower)) return true;
      return groupMatchSetsRef.current[g.id]?.has(n.id) ?? false;
    };
    const groupColor = (n: PlacedNode): string | null => {
      let color: string | null = null;
      for (const g of groupsNow) if (nodeMatchesGroup(n, g)) color = g.color;
      return color;
    };

    const clusterById = new Map(layout.clusters.map(c => [c.id, c]));
    const nodeColor = (n: PlacedNode): string => {
      const painted = groupColor(n);
      if (painted) return painted;
      const cluster = clusterById.get(n.clusterId);
      // Colour is information: only real themes (>= 30 pads) carry a
      // hue; hundreds of micro-communities in full colour is noise.
      if (!cluster || cluster.count < 30 || cluster.labelKind === 'unlinked') {
        return n.degree === 0 ? 'hsl(248 14% 52%)' : 'hsl(248 22% 64%)';
      }
      return `hsl(${cluster.hue} 38% 56%)`;
    };

    // Focus neighbourhood: pads kept at full strength, everything else
    // fades. Hover does the same, lighter.
    const focusPadIds = new Set<string>();
    let focusConcept: GraphConcept | null = null;
    let focusCluster: GraphCluster | null = null;
    if (currentFocus?.kind === 'pad') {
      focusPadIds.add(currentFocus.id);
      for (const id of layout.adjacency.get(currentFocus.id) || []) focusPadIds.add(id);
    } else if (currentFocus?.kind === 'concept') {
      focusConcept = layout.concepts.find(c => c.id === currentFocus.id) || null;
      for (const id of focusConcept?.memberIds || []) focusPadIds.add(id);
    } else if (currentFocus?.kind === 'cluster') {
      focusCluster = clusterById.get(currentFocus.id) || null;
      for (const id of focusCluster?.memberIds || []) focusPadIds.add(id);
    }
    const hoverPadIds = new Set<string>();
    if (hovered && layout.byId.has(hovered)) {
      hoverPadIds.add(hovered);
      for (const id of layout.adjacency.get(hovered) || []) hoverPadIds.add(id);
    } else if (hovered) {
      const concept = layout.concepts.find(c => c.id === hovered);
      for (const id of concept?.memberIds || []) hoverPadIds.add(id);
    }
    const emphasised = (id: string) =>
      (focusPadIds.size > 0 && focusPadIds.has(id)) || hoverPadIds.has(id);
    const anyEmphasis = focusPadIds.size > 0 || hoverPadIds.size > 0;

    // No cluster discs (they read as a rectangle of bubbles on
    // iPhone): themes are colour + name. Only a focused cluster
    // gets a soft halo so its extent is visible on demand.
    if (showClustersRef.current && focusCluster) {
      const px = sx(focusCluster.cx);
      const py = sy(focusCluster.cy);
      const pr = Math.max(24, focusCluster.radius * scale);
      ctx.beginPath();
      ctx.arc(px, py, pr, 0, Math.PI * 2);
      ctx.fillStyle = `hsla(${focusCluster.hue} 38% 52% / 0.10)`;
      ctx.fill();
      ctx.strokeStyle = `hsla(${focusCluster.hue} 38% 52% / 0.5)`;
      ctx.lineWidth = 1.4;
      ctx.stroke();
    }

    // Edges. Semantic edges disappear at very wide zoom (the discs carry
    // the structure there); incident edges of hover/focus always show.
    const showSemantic = showSemanticRef.current;
    for (const edge of edgesRef.current) {
      const a = layout.byId.get(edge.from);
      const b = layout.byId.get(edge.to);
      if (!a || !b || !isVisible(a) || !isVisible(b)) continue;
      const onPath = pathEdgesRef.current.has([a.id, b.id].sort().join('|'));
      const incident = onPath || (emphasised(a.id) && emphasised(b.id) &&
        (hovered === a.id || hovered === b.id ||
          (currentFocus?.kind === 'pad' && (currentFocus.id === a.id || currentFocus.id === b.id))));
      if (edge.kind === 'semantic' && !showSemantic && !incident) continue;
      const ax = sx(a.x); const ay = sy(a.y); const bx = sx(b.x); const by = sy(b.y);
      if (!inView(ax, ay, 80) && !inView(bx, by, 80)) continue;
      ctx.beginPath();
      ctx.moveTo(ax, ay);
      ctx.lineTo(bx, by);
      if (incident) {
        ctx.strokeStyle = accent;
        ctx.globalAlpha = onPath ? 1 : 0.85;
        ctx.lineWidth = onPath ? 2.6 : 1.6;
      } else if (anyEmphasis) {
        ctx.strokeStyle = `rgba(${textRgb},0.05)`;
        ctx.globalAlpha = 1;
        ctx.lineWidth = 1;
      } else if (edge.kind === 'wikilink') {
        ctx.strokeStyle = `rgba(${textRgb},0.42)`;
        ctx.globalAlpha = 1;
        ctx.lineWidth = 1;
      } else {
        // Thin but always there, even at the opening fit: the web of
        // links IS the Obsidian look Guilhem asked for.
        const alpha = 0.23 + 0.13 * Math.min(1, scale);
        ctx.strokeStyle = `rgba(${textRgb},${alpha.toFixed(3)})`;
        ctx.globalAlpha = 1;
        ctx.lineWidth = 0.8;
      }
      ctx.stroke();
      ctx.globalAlpha = 1;
    }

    // Concept spokes: only for hovered/focused concept, or close zoom.
    if (showConceptsRef.current) {
      for (const concept of layout.concepts) {
        const active = hovered === concept.id || focusConcept?.id === concept.id;
        if (!active) continue;
        const px = sx(concept.x);
        const py = sy(concept.y);
        if (!inView(px, py, 400)) continue;
        ctx.strokeStyle = accent;
        ctx.globalAlpha = 0.55;
        ctx.lineWidth = 1;
        ctx.beginPath();
        for (const memberId of concept.memberIds) {
          const member = layout.byId.get(memberId);
          if (!member || !isVisible(member)) continue;
          ctx.moveTo(px, py);
          ctx.lineTo(sx(member.x), sy(member.y));
        }
        ctx.stroke();
        ctx.globalAlpha = 1;
      }
    }

    // Pads: constant screen size by degree, never the old r=14 discs.
    const labelCandidates: { n: PlacedNode; px: number; py: number; priority: number }[] = [];
    for (const n of layout.nodes) {
      if (!isVisible(n)) continue;
      const px = sx(n.x);
      const py = sy(n.y);
      if (!inView(px, py, 40)) continue;
      const matched = isMatch(n);
      const isEmphasised = emphasised(n.id);
      let alpha = 1;
      if (!matched) alpha = 0.14;
      else if (anyEmphasis && !isEmphasised) alpha = 0.22;
      if (n.degree === 0) alpha = Math.min(alpha, 0.62);
      const r = nodeRadius(n.degree)
        * Math.max(0.62, Math.min(1.12, scale / 0.3))
        * (hovered === n.id ? 1.45 : 1);
      ctx.globalAlpha = alpha;
      ctx.beginPath();
      ctx.arc(px, py, r, 0, Math.PI * 2);
      ctx.fillStyle = nodeColor(n);
      ctx.fill();
      if (hovered === n.id || (currentFocus?.kind === 'pad' && currentFocus.id === n.id)
          || pathIdsRef.current.has(n.id)) {
        ctx.beginPath();
        ctx.arc(px, py, r + 3.5, 0, Math.PI * 2);
        ctx.strokeStyle = accent;
        ctx.lineWidth = pathIdsRef.current.has(n.id) ? 2.2 : 1.6;
        ctx.stroke();
      }
      if (pinnedRef.current.has(n.id)) {
        // Matte brand-violet ring: this pad sits where the user put
        // it, not where the layout computed it. No glow.
        ctx.beginPath();
        ctx.arc(px, py, r + 2, 0, Math.PI * 2);
        ctx.strokeStyle = '#AFA9EC';
        ctx.lineWidth = 1.2;
        ctx.stroke();
      }
      ctx.globalAlpha = 1;

      // Label LOD: hubs first, everyone only when zoomed in enough
      // that labels can physically fit; hard cap + collision grid below.
      let priority = -1;
      if (hovered === n.id || (currentFocus?.kind === 'pad' && currentFocus.id === n.id)) priority = 100;
      else if (search && matched) priority = 80 + n.degree;
      else if (isEmphasised && anyEmphasis) priority = 60 + n.degree;
      else if (scale >= 1.4) priority = 20 + n.degree;
      else if (scale >= 0.7 && n.degree >= 3) priority = 15 + n.degree;
      else if (scale >= 0.32 && n.degree >= 5) priority = 10 + n.degree;
      else if (n.degree >= 7) priority = 8 + n.degree; // hubs named from the opening fit
      if (priority >= 0 && matched) labelCandidates.push({ n, px, py, priority });
    }

    // Overlay labels (concepts, then themes, then hubs) share one
    // collision set of screen rectangles: nothing overlaps, the
    // biggest subjects win, budgets grow with zoom but never hit 0
    // at the opening fit (the iPhone capture showed one label total).
    const overlayRects: { x: number; y: number; w: number; h: number }[] = [];
    const overlayFree = (x: number, y: number, w: number, h: number): boolean => {
      for (const r of overlayRects) {
        if (Math.abs(r.x - x) * 2 < r.w + w + 6 && Math.abs(r.y - y) * 2 < r.h + h + 4) return false;
      }
      overlayRects.push({ x, y, w, h });
      return true;
    };
    // Pill placement with small deterministic nudges: big-theme
    // centroids pile up near the centre, a pure reject loses most
    // labels on iPhone (3 pills drawn for a budget of 7).
    const overlayPlace = (x: number, y: number, w: number, h: number) => {
      const offsets: [number, number][] = [
        [0, 0], [0, -30], [0, 30], [-84, 0], [84, 0],
        [-84, -30], [84, -30], [-84, 30], [84, 30], [0, -60], [0, 60],
      ];
      for (const [dx, dy] of offsets) {
        const nx = x + dx;
        const ny = y + dy;
        if (nx - w / 2 < 4 || nx + w / 2 > width - 4 || ny < 14 || ny > height - 14) continue;
        if (overlayFree(nx, ny, w, h)) return { x: nx, y: ny };
      }
      return null;
    };
    if (showConceptsRef.current) {
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      const conceptBudget = scale < fitScaleRef.current * 0.35 ? 3 : width < 640
        ? (scale < 0.5 ? 7 : 14)
        : (scale < 0.5 ? 16 : 26);
      const clusterNames = new Set(
        layout.clusters.map(c => (c.label || '').replace(/ \(\d+\)$/, '').toLowerCase()),
      );
      const visibleConcepts = [...layout.concepts]
        .filter(c => scale >= 0.55 || !clusterNames.has(c.label.toLowerCase()))
        .sort((a, b) => b.count - a.count)
        .slice(0, conceptBudget);
      for (const concept of visibleConcepts) {
        const px = sx(concept.x);
        const py = sy(concept.y);
        if (!inView(px, py, 120)) continue;
        const active = hovered === concept.id || focusConcept?.id === concept.id;
        const fontSize = active ? 13 : 11.5;
        ctx.font = `600 ${fontSize}px system-ui, sans-serif`;
        const label = `${concept.label} · ${concept.count}`;
        const w = ctx.measureText(label).width + 18;
        const h = 22;
        const placed = active ? { x: px, y: py } : overlayPlace(px, py, w, h);
        if (!placed) continue;
        const pillX = placed.x;
        const pillY = placed.y;
        ctx.globalAlpha = anyEmphasis && !active && focusConcept ? 0.35 : 1;
        ctx.beginPath();
        ctx.roundRect(pillX - w / 2, pillY - h / 2, w, h, 11);
        ctx.fillStyle = active ? accent : BRAND_VIOLET;
        ctx.fill();
        if (concept.kind === 'content') {
          // Content concepts (#341) carry a dashed inner ring: same
          // brand violet, provenance visible without opening focus.
          ctx.save();
          ctx.setLineDash([3, 3]);
          ctx.strokeStyle = 'rgba(255,255,255,0.85)';
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.roundRect(pillX - w / 2 + 2.5, pillY - h / 2 + 2.5, w - 5, h - 5, 9);
          ctx.stroke();
          ctx.restore();
        }
        ctx.fillStyle = '#ffffff';
        ctx.fillText(label, pillX, pillY + 0.5);
        ctx.globalAlpha = 1;
      }
    }

    // Cluster names on top of discs, only when the disc is big enough
    // on screen to carry a name without colliding with everything.
    if (showClustersRef.current) {
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      const conceptNames = new Set(layout.concepts.map(c => c.label.toLowerCase()));
      let unlinkedNamed = false;
      const named = [...layout.clusters]
        .filter(c => c.count >= 12 || c.labelKind === 'unlinked')
        .sort((a, b) => b.count - a.count)
        .slice(0, width < 640 ? 26 : 70);
      let clusterLabelsDrawn = 0;
      const clusterBudget = width < 640 ? (scale < 0.5 ? 5 : 10) : (scale < 0.5 ? 12 : 26);
      for (const cluster of named) {
        if (clusterLabelsDrawn >= clusterBudget) break;
        if (!cluster.label) {
          if (unlinkedNamed) continue;
          unlinkedNamed = true;
        } else if (conceptNames.has(cluster.label.replace(/ \(\d+\)$/, '').toLowerCase())) {
          continue; // concept pill already says it
        }
        const px = sx(cluster.cx);
        const py = sy(cluster.cy);
        if (!inView(px, py, 80)) continue;
        const name = cluster.label ?? t('graph.unlinked');
        ctx.font = `600 ${width < 640 ? 10.5 : 12}px system-ui, sans-serif`;
        const label = width < 640 ? name : `${name} · ${cluster.count}`;
        const w = ctx.measureText(label).width + 16;
        const placedLabel = overlayPlace(px, py, w, 22);
        if (!placedLabel) continue;
        clusterLabelsDrawn++;
        const labelX = placedLabel.x;
        const labelY = placedLabel.y;
        ctx.beginPath();
        ctx.roundRect(labelX - w / 2, labelY - 11, w, 22, 11);
        ctx.fillStyle = bg0;
        ctx.globalAlpha = 0.82;
        ctx.fill();
        ctx.globalAlpha = 1;
        ctx.strokeStyle = `hsla(${cluster.hue} 38% 52% / 0.5)`;
        ctx.lineWidth = 1;
        ctx.stroke();
        ctx.fillStyle = text0;
        ctx.fillText(label, labelX, labelY + 0.5);
      }
    }

    // Pad labels with collision avoidance and a hard per-frame budget.
    labelCandidates.sort((a, b) => b.priority - a.priority);
    const occupied = new Set<string>();
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    let drawn = 0;
    for (const candidate of labelCandidates) {
      if (drawn >= MAX_LABELS_PER_FRAME) break;
      const cellX = Math.floor(candidate.px / 124);
      const cellY = Math.floor(candidate.py / 23);
      const key = `${cellX},${cellY}`;
      if (candidate.priority < 60 && occupied.has(key)) continue;
      if (candidate.priority < 60 && !overlayFree(candidate.px, candidate.py + 12, 84, 16)) continue;
      occupied.add(key);
      const { n, px, py } = candidate;
      ctx.font = `${candidate.priority >= 60 ? '600 ' : ''}11px system-ui, sans-serif`;
      ctx.fillStyle = candidate.priority >= 60 ? text0 : text2;
      const label = n.label.length > 26 ? `${n.label.slice(0, 24)}…` : n.label;
      ctx.strokeStyle = bg0;
      ctx.lineWidth = 3;
      ctx.globalAlpha = 0.75;
      ctx.strokeText(label, px, py + 7);
      ctx.globalAlpha = 1;
      ctx.fillText(label, px, py + 7);
      drawn++;
    }
  }, [t]);

  useEffect(() => { drawRef.current = draw; }, [draw]);

  // ── Load ────────────────────────────────────────────────────────────────
  // One loader for every level: '' (default: pads, or themes past the
  // node cap), '?level=themes', '?level=pads', '?theme=tag:x'.
  const loadGraph = useCallback((query: string) => {
    const seq = ++loadSeqRef.current;
    setLoading(true);
    setLoadError('');
    setFocus(null);
    // Save any not-yet-flushed drag into the map it was made in,
    // then address the new map's pins (theme drill-down = own map).
    flushPins();
    const themeParam = new URLSearchParams(
      query.startsWith('?') ? query.slice(1) : query,
    ).get('theme');
    pinsThemeRef.current = themeParam;
    // Pins are best-effort: if that request fails, the deterministic
    // graph still opens exactly as before.
    const pinsPromise = api.get<{ pins: GraphPin[] }>(
      withWorkspaceScope(graphPinsPath(themeParam), workspaceScope),
    ).then(r => r.pins || []).catch(() => [] as GraphPin[]);
    api.get<{
      nodes: PlacedNode[]; edges: GraphEdge[]; indexed_nodes?: number;
      truncated?: boolean; limit?: number; concepts?: GraphServerConcept[];
      mode?: string; total?: number; themes?: GraphTheme[];
      pinned_themes?: GraphPinnedTheme[];
      unthemed?: number; theme?: GraphTheme | null;
    }>(withWorkspaceScope(`/api/pad/graph${query}`, workspaceScope))
      .then(async (payload) => {
        const pins = await pinsPromise;
        if (seq !== loadSeqRef.current) return;
        const { nodes, edges, truncated, concepts } = payload;
        if (payload.mode === 'themes') {
          // Aggregates only: no nodes shipped, nothing to lay out.
          setThemesOverview({
            total: payload.total || 0,
            unthemed: payload.unthemed || 0,
            themes: payload.themes || [],
            pinnedThemes: payload.pinned_themes || [],
          });
          setActiveTheme(null);
          rawGraphRef.current = { nodes: [], edges: [], concepts: [] };
          layoutRef.current = buildGraphLayout([], [], []);
          edgesRef.current = [];
          pinnedRef.current = new Set();
          setPinnedIds(new Set());
          setGraphStats({ nodes: 0, edges: 0, clusters: 0, concepts: 0, truncated: false });
          setLoading(false);
          setLayoutVersion(v => v + 1);
          return;
        }
        setThemesOverview(null);
        setActiveTheme(payload.theme || null);
        rawGraphRef.current = { nodes, edges, concepts: concepts || [] };
        const layout = buildGraphLayout(nodes, edges, concepts || []);
        // Pins fetched above belong to this exact map (whole library
        // or this theme), so they apply verbatim either way.
        const placed = applyGraphPins(layout, pins);
        pinnedRef.current = placed;
        setPinnedIds(placed);
        layoutRef.current = layout;
        edgesRef.current = edges;
        setGraphStats({
          nodes: nodes.length, edges: edges.length,
          clusters: layout.clusters.length, concepts: layout.concepts.length,
          truncated: !!truncated,
        });
        const timestamps = nodes
          .map(n => (n.created_at ? new Date(n.created_at).getTime() : NaN))
          .filter(ts => !isNaN(ts));
        const dayMs = 86_400_000;
        const range: [number, number] = timestamps.length
          ? [Math.min(...timestamps) - dayMs, Math.max(...timestamps) + dayMs]
          : [Date.now() - dayMs, Date.now() + dayMs];
        setDataRange(range);
        setTimelineRange(range);
        timelineRangeRef.current = range;
        setLoading(false);
        setLayoutVersion(v => v + 1);
        requestAnimationFrame(() => fitView());
      })
      .catch((error) => {
        if (seq === loadSeqRef.current) {
          setLoadError(error instanceof Error ? error.message : String(error));
          setLoading(false);
        }
      });
  }, [workspaceScope, fitView, flushPins]);

  useEffect(() => { loadGraph(''); }, [loadGraph]);

  // ── Canvas resize: keep centre, never reset the user's zoom ───────────
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ro = new ResizeObserver(() => {
      // Header wrap / rotation change the stage size after load;
      // keep fitting until the user takes over the camera.
      if (!interactedRef.current && layoutRef.current) fitView();
      else requestDraw();
    });
    ro.observe(canvas);
    return () => ro.disconnect();
  }, [fitView, requestDraw]);

  // ── Hit testing (screen space, concepts first) ─────────────────────────
  const hitTest = useCallback((cx: number, cy: number): Focus => {
    const layout = layoutRef.current;
    if (!layout) return null;
    const { x: tx, y: ty, scale } = transformRef.current;
    if (showConceptsRef.current) {
      for (const concept of layout.concepts) {
        const px = concept.x * scale + tx;
        const py = concept.y * scale + ty;
        if (Math.abs(cx - px) < 70 && Math.abs(cy - py) < 16) {
          return { kind: 'concept', id: concept.id };
        }
      }
    }
    let best: PlacedNode | null = null;
    let bestDist = 14; // generous touch target in screen px
    for (const n of layout.nodes) {
      const px = n.x * scale + tx;
      const py = n.y * scale + ty;
      const dist = Math.hypot(px - cx, py - cy);
      if (dist < bestDist) { best = n; bestDist = dist; }
    }
    if (best) return { kind: 'pad', id: best.id };
    if (showClustersRef.current) {
      for (const cluster of layout.clusters) {
        if (cluster.count < 12 && cluster.labelKind !== 'unlinked') continue;
        const px = cluster.cx * scale + tx;
        const py = cluster.cy * scale + ty;
        if (Math.abs(px - cx) < 64 && Math.abs(py - cy) < 16) {
          return { kind: 'cluster', id: cluster.id };
        }
      }
    }
    return null;
  }, []);

  // ── Gestures: pan, pinch, wheel, tap-to-focus ──────────────────────────
  const onPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    interactedRef.current = true;
    const canvas = canvasRef.current;
    if (!canvas) return;
    canvas.setPointerCapture(e.pointerId);
    pointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const t = transformRef.current;
    if (pointersRef.current.size === 2) {
      const [a, b] = [...pointersRef.current.values()] as [{ x: number; y: number }, { x: number; y: number }];
      gestureRef.current = {
        mode: 'pinch', startX: e.clientX, startY: e.clientY,
        panX: t.x, panY: t.y,
        pinchDist: Math.hypot(a.x - b.x, a.y - b.y) || 1,
        pinchScale: t.scale,
        midX: (a.x + b.x) / 2, midY: (a.y + b.y) / 2,
        moved: true,
      };
    } else {
      // Mouse drag on a pad pulls the pad (Obsidian feel); touch
      // always pans, so navigating the dense map stays predictable.
      const rect = canvas.getBoundingClientRect();
      const hit = e.pointerType === 'mouse'
        ? hitTest(e.clientX - rect.left, e.clientY - rect.top) : null;
      gestureRef.current = {
        mode: hit?.kind === 'pad' ? 'node' : 'pan',
        nodeId: hit?.kind === 'pad' ? hit.id : undefined,
        startX: e.clientX, startY: e.clientY,
        panX: t.x, panY: t.y, pinchDist: 1, pinchScale: t.scale,
        midX: e.clientX, midY: e.clientY, moved: false,
      };
    }
  };

  const onPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    if (pointersRef.current.has(e.pointerId)) {
      pointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    }
    const gesture = gestureRef.current;
    const transform = transformRef.current;
    if (gesture?.mode === 'pinch' && pointersRef.current.size >= 2) {
      const [a, b] = [...pointersRef.current.values()] as [{ x: number; y: number }, { x: number; y: number }];
      const dist = Math.hypot(a.x - b.x, a.y - b.y) || 1;
      const midX = (a.x + b.x) / 2 - rect.left;
      const midY = (a.y + b.y) / 2 - rect.top;
      const startMidX = gesture.midX - rect.left;
      const startMidY = gesture.midY - rect.top;
      const newScale = clampScale(gesture.pinchScale * (dist / gesture.pinchDist));
      transform.x = midX - (startMidX - gesture.panX) * (newScale / gesture.pinchScale);
      transform.y = midY - (startMidY - gesture.panY) * (newScale / gesture.pinchScale);
      transform.scale = newScale;
      requestDraw();
      return;
    }
    if (gesture?.mode === 'node' && gesture.nodeId && pointersRef.current.size === 1) {
      const dx = e.clientX - gesture.startX;
      const dy = e.clientY - gesture.startY;
      if (Math.abs(dx) + Math.abs(dy) > 4) gesture.moved = true;
      if (gesture.moved) {
        const node = layoutRef.current?.byId.get(gesture.nodeId);
        if (node) {
          node.x = (e.clientX - rect.left - transform.x) / transform.scale;
          node.y = (e.clientY - rect.top - transform.y) / transform.scale;
          requestDraw();
        }
      }
      return;
    }
    if (gesture?.mode === 'pan' && pointersRef.current.size === 1) {
      const dx = e.clientX - gesture.startX;
      const dy = e.clientY - gesture.startY;
      if (Math.abs(dx) + Math.abs(dy) > 4) gesture.moved = true;
      if (gesture.moved) {
        transform.x = gesture.panX + dx;
        transform.y = gesture.panY + dy;
        requestDraw();
      }
      return;
    }
    // Hover (mouse only; touch has no hover and goes through tap).
    if (e.pointerType !== 'mouse') return;
    const hit = hitTest(e.clientX - rect.left, e.clientY - rect.top);
    const hitId = hit && hit.kind !== 'cluster' ? hit.id : null;
    if (hoveredRef.current !== hitId) {
      hoveredRef.current = hitId;
      requestDraw();
    }
    const layout = layoutRef.current;
    if (hit?.kind === 'pad' && layout) {
      const tipW = Math.min(240, window.innerWidth - 24);
      setTooltip({
        x: Math.max(12, Math.min(e.clientX + 12, window.innerWidth - tipW - 12)),
        y: Math.max(12, Math.min(e.clientY - 8, window.innerHeight - 64)),
        label: layout.byId.get(hit.id)?.label || '',
      });
      canvas.style.cursor = 'pointer';
    } else if (hit?.kind === 'concept' && layout) {
      const concept = layout.concepts.find(c => c.id === hit.id);
      setTooltip({
        x: Math.max(12, Math.min(e.clientX + 12, window.innerWidth - 252)),
        y: Math.max(12, Math.min(e.clientY - 8, window.innerHeight - 64)),
        label: concept ? t('graph.conceptTooltip', { label: concept.label, count: concept.count }) : '',
      });
      canvas.style.cursor = 'pointer';
    } else {
      setTooltip(null);
      canvas.style.cursor = 'grab';
    }
  };

  const endPointer = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current;
    const gesture = gestureRef.current;
    pointersRef.current.delete(e.pointerId);
    if (pointersRef.current.size > 0) return;
    gestureRef.current = null;
    if (gesture?.mode === 'node' && gesture.moved && gesture.nodeId) {
      // Dragging a pad pins it: the place survives reloads and
      // follows the user to their other devices (#343), in the
      // whole-library graph and inside a theme view alike (each
      // map keeps its own positions).
      const node = layoutRef.current?.byId.get(gesture.nodeId);
      if (node) {
        dirtyPinsRef.current.set(node.id, { pad_id: node.id, x: node.x, y: node.y });
        if (!pinnedRef.current.has(node.id)) {
          pinnedRef.current = new Set(pinnedRef.current).add(node.id);
          setPinnedIds(pinnedRef.current);
        }
        schedulePinSave();
        requestDraw();
      }
      return;
    }
    if (!canvas || !gesture || gesture.moved || gesture.mode === 'pinch') return;
    const rect = canvas.getBoundingClientRect();
    const hit = hitTest(e.clientX - rect.left, e.clientY - rect.top);
    if (pathModeRef.current && hit?.kind === 'pad') {
      pickPathNode(hit.id);
    } else if (hit?.kind === 'cluster') {
      const cluster = layoutRef.current?.clusters.find(c => c.id === hit.id);
      setFocus(hit);
      if (cluster) {
        const targetScale = clampScale(Math.min(1.1, Math.min(
          canvas.clientWidth / (cluster.radius * 2.3),
          canvas.clientHeight / (cluster.radius * 2.3),
        )));
        transformRef.current.scale = Math.max(transformRef.current.scale, targetScale);
        centerOn(cluster.cx, cluster.cy);
      }
    } else {
      setFocus(hit);
    }
  };

  const onWheel = (e: React.WheelEvent<HTMLCanvasElement>) => {
    interactedRef.current = true;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const t = transformRef.current;
    const factor = Math.exp(-e.deltaY * 0.0011);
    const newScale = clampScale(t.scale * factor);
    t.x = mx - (mx - t.x) * (newScale / t.scale);
    t.y = my - (my - t.y) * (newScale / t.scale);
    t.scale = newScale;
    requestDraw();
  };

  const onDoubleClick = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const hit = hitTest(e.clientX - rect.left, e.clientY - rect.top);
    const layout = layoutRef.current;
    if (hit?.kind === 'pad' && layout) {
      const node = layout.byId.get(hit.id);
      if (node) { setFocus(hit); centerOn(node.x, node.y, 1.4); }
    } else {
      zoomBy(1.6);
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { setFocus(null); setSearchOpen(false); }
      if (e.key === '+' || e.key === '=') zoomBy(1.3);
      if (e.key === '-') zoomBy(1 / 1.3);
      if (e.key === '0') fitView();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [zoomBy, fitView]);

  // ── Search results ──────────────────────────────────────────────────────
  const searchResults = useMemo(() => {
    void layoutVersion;
    const layout = layoutRef.current;
    const query = search.trim().toLowerCase();
    if (!layout || query.length < 2) return [];
    return layout.nodes
      .filter(n => n.label.toLowerCase().includes(query) ||
        (n.tags || []).some(tag => tag.toLowerCase().includes(query)))
      .sort((a, b) => b.degree - a.degree)
      .slice(0, 8);
  }, [search, layoutVersion]);

  const focusPad = (id: string, center = true) => {
    const node = layoutRef.current?.byId.get(id);
    setFocus({ kind: 'pad', id });
    setSearchOpen(false);
    if (node && center) centerOn(node.x, node.y, 0.9);
  };

  const rangeFmt = (ts: number) =>
    new Date(ts).toLocaleDateString(i18n.language, { day: '2-digit', month: 'short', year: 'numeric' });

  const layout = layoutRef.current;
  const focusedPad = focus?.kind === 'pad' ? layout?.byId.get(focus.id) : undefined;
  const focusedConcept = focus?.kind === 'concept'
    ? layout?.concepts.find(c => c.id === focus.id) : undefined;
  const focusedCluster = focus?.kind === 'cluster'
    ? layout?.clusters.find(c => c.id === focus.id) : undefined;
  const neighbours = focusedPad && layout
    ? (layout.adjacency.get(focusedPad.id) || [])
        .map(id => layout.byId.get(id))
        .filter((n): n is PlacedNode => !!n)
        .sort((a, b) => b.degree - a.degree)
        .slice(0, 12)
    : [];
  const conceptMembers = focusedConcept && layout
    ? focusedConcept.memberIds
        .map(id => layout.byId.get(id))
        .filter((n): n is PlacedNode => !!n)
        .slice(0, 20)
    : [];

  return (
    <div className="graph-overlay">
      <div className="graph-header">
        <div className="graph-header__title">
          <Network size={16} />
          {t('sidebar.graph')}
          {!loading && themesOverview && (
            <small>
              {t('graph.themesStats', {
                total: themesOverview.total,
                themes: themesOverview.themes.length,
              })}
            </small>
          )}
          {!loading && !themesOverview && (
            <small>
              {activeTheme && <>{activeTheme.label}{' · '}</>}
              {t('graph.stats', { nodes: graphStats.nodes, edges: graphStats.edges })}
              {' · '}{t('graph.statsClusters', { clusters: graphStats.clusters, concepts: graphStats.concepts })}
              {graphStats.truncated && <> · {t('graph.truncated')}</>}
            </small>
          )}
        </div>
        <div className="graph-header__actions">
          <div className="graph-search-wrap">
            <div className="graph-search">
              <Search size={12} />
              <input
                placeholder={t('graph.searchPlaceholder')}
                aria-label={t('graph.searchPlaceholder')}
                role="combobox"
                aria-expanded={searchOpen && searchResults.length > 0}
                aria-controls={searchOpen && searchResults.length > 0 ? 'graph-search-listbox' : undefined}
                aria-autocomplete="list"
                aria-activedescendant={searchOpen && searchResults.length > 0
                  ? `graph-search-option-${Math.min(searchActiveIndex, searchResults.length - 1)}`
                  : undefined}
                value={search}
                onChange={e => { setSearch(e.target.value); setSearchOpen(true); setSearchActiveIndex(0); }}
                onFocus={() => setSearchOpen(true)}
                onKeyDown={e => {
                  // Combobox keyboard pattern, aligned on CommandPalette:
                  // arrows move the highlighted result while focus
                  // stays in the input (aria-activedescendant), Enter opens
                  // the highlighted pad, Escape closes the results only
                  // (without clearing the graph focus behind).
                  if (e.key === 'ArrowDown' && searchResults.length > 0) {
                    e.preventDefault(); setSearchOpen(true);
                    setSearchActiveIndex(i => Math.min(i + 1, searchResults.length - 1));
                  } else if (e.key === 'ArrowUp' && searchResults.length > 0) {
                    e.preventDefault(); setSearchOpen(true);
                    setSearchActiveIndex(i => Math.max(i - 1, 0));
                  } else if (e.key === 'Enter' && searchOpen && searchResults.length > 0) {
                    e.preventDefault();
                    const node = searchResults[Math.min(searchActiveIndex, searchResults.length - 1)];
                    if (node) { if (pathMode) { pickPathNode(node.id); setSearchOpen(false); } else focusPad(node.id); }
                  } else if (e.key === 'Escape' && searchOpen) {
                    e.preventDefault(); e.stopPropagation(); setSearchOpen(false);
                  }
                }}
              />
              {search && (
                <button
                  className="graph-search__clear"
                  aria-label={t('graph.clearSearch')}
                  onClick={() => { setSearch(''); setSearchOpen(false); }}
                >
                  <X size={12} />
                </button>
              )}
            </div>
            <div role="status" style={{ position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0 0 0 0)', whiteSpace: 'nowrap' }}>
              {searchOpen && searchResults.length > 0 ? t('command.resultsCount', { count: searchResults.length }) : ''}
            </div>
            {searchOpen && searchResults.length > 0 && (
              <div className="graph-search-results" role="listbox" id="graph-search-listbox" aria-label={t('graph.searchPlaceholder')}>
                {searchResults.map((node, idx) => {
                  const isActive = idx === Math.min(searchActiveIndex, searchResults.length - 1);
                  return (
                    <button
                      key={node.id}
                      id={`graph-search-option-${idx}`}
                      role="option"
                      tabIndex={-1}
                      aria-selected={isActive}
                      className={isActive ? 'graph-search-results__option--active' : undefined}
                      onMouseEnter={() => setSearchActiveIndex(idx)}
                      onClick={() => { if (pathMode) { pickPathNode(node.id); setSearchOpen(false); } else focusPad(node.id); }}
                    >
                      <span>{node.label}</span>
                      <small>{t(TYPE_LABEL_KEYS[node.type] || 'command.typeDocument')}</small>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
          <button
            className={`graph-header__filters-btn${pathMode ? ' active' : ''}`}
            onClick={() => {
              setPathMode(v => !v);
              setPathFrom(null); setPathTo(null); setPathIds(null);
              pathIdsRef.current = new Set(); pathEdgesRef.current = new Set();
              requestDraw();
            }}
            title={t('graph.pathMode')}
            aria-label={t('graph.pathMode')}
            aria-pressed={pathMode}
          >
            <Route size={14} />
          </button>
          <button
            className={`graph-header__filters-btn${showControls ? ' active' : ''}`}
            onClick={() => setShowControls(v => !v)}
            title={t('graph.filters')}
            aria-label={t('graph.filters')}
          >
            <SlidersHorizontal size={14} />
          </button>
          <button className="graph-header__close" onClick={onClose} aria-label={t('graph.close')}><X size={18} /></button>
        </div>
      </div>

      {pathMode && (
        <div className="graph-path" role="status">
          {!pathFrom && <span>{t('graph.pathPickFrom')}</span>}
          {pathFrom && !pathTo && (
            <span>{t('graph.pathPickTo', { from: layout?.byId.get(pathFrom)?.label || '' })}</span>
          )}
          {pathFrom && pathTo && pathIds && (
            <>
              <span>{t('graph.pathFound', { count: pathIds.length - 1 })}</span>
              {pathIds.map((id, i) => (
                <span key={id} className="graph-path__step">
                  {i > 0 && <span aria-hidden="true"> → </span>}
                  <button onClick={() => focusPad(id)}>{layout?.byId.get(id)?.label || id}</button>
                </span>
              ))}
            </>
          )}
          {pathFrom && pathTo && !pathIds && <span>{t('graph.pathNone')}</span>}
          {(pathFrom || pathTo) && (
            <button
              className="graph-path__clear"
              onClick={() => {
                setPathFrom(null); setPathTo(null); setPathIds(null);
                pathIdsRef.current = new Set(); pathEdgesRef.current = new Set();
                requestDraw();
              }}
            >
              {t('graph.pathClear')}
            </button>
          )}
        </div>
      )}

      {showControls && (
        <div className="graph-controls">
          <div className="graph-controls__row">
            {themesOverview ? (
              <button className="graph-controls__reset" onClick={() => loadGraph('?level=pads')}>
                {t('graph.showAllPads')}
              </button>
            ) : (
              <button className="graph-controls__reset" onClick={() => loadGraph('?level=themes')}>
                {t('graph.showThemes')}
              </button>
            )}
          </div>
          <label className="graph-controls__row">
            <input type="checkbox" checked={showClusters} onChange={e => setShowClusters(e.target.checked)} />
            {t('graph.showClusters')}
          </label>
          <label className="graph-controls__row">
            <input type="checkbox" checked={showConcepts} onChange={e => setShowConcepts(e.target.checked)} />
            {t('graph.showConcepts')}
          </label>
          <label className="graph-controls__row">
            <input type="checkbox" checked={showSemantic} onChange={e => setShowSemantic(e.target.checked)} />
            {t('graph.showSemantic')}
          </label>
          <label className="graph-controls__row">
            <input type="checkbox" checked={showUnconnected} onChange={e => setShowUnconnected(e.target.checked)} />
            {t('graph.showUnconnected')}
          </label>
          {pinnedIds.size > 0 && (
            <div className="graph-controls__row">
              <button className="graph-controls__reset" onClick={resetPins}>
                {t('graph.resetPins', { count: pinnedIds.size })}
              </button>
            </div>
          )}

          <div className="graph-controls__row graph-controls__row--timeline">
            <span>{t('graph.period', { from: rangeFmt(timelineRange[0]), to: rangeFmt(timelineRange[1]) })}</span>
            <div className="graph-controls__timeline">
              <input
                type="range"
                aria-label={t('graph.periodStart')}
                min={dataRange[0]} max={dataRange[1]} step={3_600_000}
                value={timelineRange[0]}
                onChange={e => setTimelineRange([Math.min(Number(e.target.value), timelineRange[1]), timelineRange[1]])}
              />
              <input
                type="range"
                aria-label={t('graph.periodEnd')}
                min={dataRange[0]} max={dataRange[1]} step={3_600_000}
                value={timelineRange[1]}
                onChange={e => setTimelineRange([timelineRange[0], Math.max(Number(e.target.value), timelineRange[0])])}
              />
            </div>
            {(timelineRange[0] !== dataRange[0] || timelineRange[1] !== dataRange[1]) && (
              <button className="graph-controls__reset" onClick={() => setTimelineRange(dataRange)}>
                {t('graph.resetPeriod')}
              </button>
            )}
          </div>

          <div className="graph-controls__row graph-controls__groups">
            <span>
              {t('graph.colorGroups')}
              <span className="graph-controls__groups-hint">
                {' '}{t('graph.colorGroupsHint')}
              </span>
            </span>
            <div className="graph-controls__presets">
              <select
                className="graph-controls__preset-select"
                aria-label={t('graph.presetLabel')}
                value={selectedPreset}
                onChange={e => loadPreset(e.target.value)}
              >
                <option value="">{t('graph.presetPlaceholder')}</option>
                {Object.keys(presets).map(name => (
                  <option key={name} value={name}>{name}</option>
                ))}
              </select>
              {selectedPreset && (
                <button
                  className="graph-controls__preset-delete"
                  onClick={() => deletePreset(selectedPreset)}
                  title={t('graph.deletePreset')}
                  aria-label={t('graph.deletePreset')}
                >
                  <X size={11} />
                </button>
              )}
              {showPresetInput ? (
                <form
                  className="graph-controls__preset-save-form"
                  onSubmit={e => { e.preventDefault(); savePreset(); }}
                >
                  <input
                    autoFocus
                    type="text"
                    placeholder={t('graph.presetNamePlaceholder')}
                    aria-label={t('graph.presetNamePlaceholder')}
                    value={newPresetName}
                    onChange={e => setNewPresetName(e.target.value)}
                    onKeyDown={e => { if (e.key === 'Escape') setShowPresetInput(false); }}
                  />
                  <button type="submit">{t('contextMenu.confirm')}</button>
                </form>
              ) : (
                <button
                  className="graph-controls__preset-save"
                  onClick={() => setShowPresetInput(true)}
                  disabled={groups.length === 0}
                  title={groups.length === 0 ? t('graph.savePresetDisabledTitle') : t('graph.savePresetTitle')}
                >
                  {t('graph.savePreset')}
                </button>
              )}
            </div>
            {groups.map(g => (
              <div key={g.id} className="graph-controls__group">
                <div className="graph-controls__group-row">
                  <input
                    type="color"
                    value={g.color}
                    onChange={e => updateGroup(g.id, { color: e.target.value })}
                    title={t('graph.groupColor')}
                    aria-label={t('graph.groupColor')}
                  />
                  <input
                    type="text"
                    placeholder={t('graph.groupQueryPlaceholder')}
                    aria-label={t('graph.groupQueryLabel')}
                    value={g.query}
                    onChange={e => updateGroup(g.id, { query: e.target.value })}
                  />
                  <button
                    className="graph-controls__group-remove"
                    onClick={() => removeGroup(g.id)}
                    title={t('graph.deleteGroup')}
                    aria-label={t('graph.deleteGroup')}
                  >
                    <X size={12} />
                  </button>
                </div>
                {groupErrors[g.id] && (
                  <span className="graph-controls__group-error">{groupErrors[g.id]}</span>
                )}
              </div>
            ))}
            <button className="graph-controls__add-group" onClick={addGroup}>
              {t('graph.newGroup')}
            </button>
          </div>
        </div>
      )}

      {loading && (
        <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--ap-text2)', fontSize: 14 }}>
          {t('graph.loading')}
        </div>
      )}
      {!loading && loadError && (
        <div className="graph-empty">{t('graph.loadError', { error: loadError })}</div>
      )}
      {!loading && !loadError && graphStats.nodes > 0 && graphStats.edges === 0 && (
        <div className="graph-empty graph-empty--hint">
          <Trans i18nKey="graph.noLinksHint" components={{ code: <code /> }} />
        </div>
      )}

      <div className="graph-stage">
        <canvas
          ref={canvasRef}
          role="img"
          aria-label={t('graph.canvasLabel')}
          className="graph-canvas"
          style={{ display: loading ? 'none' : 'block', touchAction: 'none' }}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={endPointer}
          onPointerCancel={endPointer}
          onWheel={onWheel}
          onDoubleClick={onDoubleClick}
          onPointerLeave={() => { hoveredRef.current = null; setTooltip(null); requestDraw(); }}
        />

        {!loading && !loadError && themesOverview && (
          <section className="graph-themes" aria-label={t('graph.themesTitle')}>
            <h3>{t('graph.themesTitle')}</h3>
            <p>{t('graph.themesHint', { total: themesOverview.total })}</p>
            <p className="graph-themes__pin-hint">{t('graph.themePinHint')}</p>
            {themePinError && (
              <p className="graph-themes__pin-error" role="alert">{themePinError}</p>
            )}
            {themesOverview.pinnedThemes.length > 0 && (
              <p className="graph-themes__pinned-label">{t('graph.pinnedThemes')}</p>
            )}
            {themesOverview.themes.length === 0
              && themesOverview.pinnedThemes.length === 0 ? (
              <p className="graph-themes__empty">{t('graph.themesEmpty')}</p>
            ) : (
              <ul className="graph-themes__list">
                {orderGraphThemes(
                  themesOverview.themes, themesOverview.pinnedThemes,
                ).map(({ theme, pinned, available }) => (
                  <li key={theme.id} className={pinned ? 'is-pinned' : undefined}>
                    {available ? (
                      <button
                        onClick={() => loadGraph(`?theme=${encodeURIComponent(theme.id)}`)}
                        aria-label={t('graph.themeOpen', { label: theme.label, count: theme.count })}
                      >
                        <span className="graph-themes__label">
                          {theme.kind === 'tag' ? `#${theme.label}` : theme.label}
                        </span>
                        <span className="graph-themes__count">{theme.count}</span>
                      </button>
                    ) : (
                      <span className="graph-themes__unavailable">
                        <span className="graph-themes__label">
                          {theme.kind === 'tag' ? `#${theme.label}` : theme.label}
                        </span>
                        <span className="graph-themes__count">
                          {t('graph.themeUnavailable', { count: theme.count })}
                        </span>
                      </span>
                    )}
                    <button
                      type="button"
                      className="graph-themes__pin"
                      aria-pressed={pinned}
                      aria-label={t(pinned ? 'graph.unpinTheme' : 'graph.pinTheme', { label: theme.label })}
                      title={t(pinned ? 'graph.unpinTheme' : 'graph.pinTheme', { label: theme.label })}
                      onClick={() => toggleThemePin(theme, pinned)}
                    >
                      <Pin size={14} aria-hidden="true" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {themesOverview.unthemed > 0 && (
              <p className="graph-themes__unthemed">
                {t('graph.themesUnthemed', { count: themesOverview.unthemed })}
              </p>
            )}
          </section>
        )}

        {!loading && activeTheme && (
          <div className="graph-theme-bar">
            <button
              className="graph-theme-back"
              onClick={() => loadGraph('?level=themes')}
            >
              ← {t('graph.backToThemes')}
            </button>
            <button
              type="button"
              className="graph-theme-pin"
              aria-pressed={!!activeTheme.pinned}
              onClick={() => toggleThemePin(activeTheme, !!activeTheme.pinned)}
            >
              <Pin size={14} aria-hidden="true" />
              {t(activeTheme.pinned ? 'graph.unpinThisTheme' : 'graph.pinThisTheme')}
            </button>
            <span className="graph-theme-bar__hint">{t('graph.themeDragHint')}</span>
            {themePinError && (
              <span className="graph-theme-pin-error" role="alert">{themePinError}</span>
            )}
          </div>
        )}

        {!loading && (
          <div className="graph-zoom" role="group" aria-label={t('graph.zoom')}>
            <button onClick={() => zoomBy(1.4)} aria-label={t('graph.zoomIn')} title={t('graph.zoomIn')}><Plus size={16} /></button>
            <button onClick={() => zoomBy(1 / 1.4)} aria-label={t('graph.zoomOut')} title={t('graph.zoomOut')}><Minus size={16} /></button>
            <button onClick={fitView} aria-label={t('graph.zoomFit')} title={t('graph.zoomFit')}><Maximize size={15} /></button>
          </div>
        )}

        {(focusedPad || focusedConcept || focusedCluster) && (
          <aside className="graph-focus" aria-label={t('graph.focusPanel')}>
            <button className="graph-focus__close" onClick={() => setFocus(null)} aria-label={t('graph.clearFocus')}>
              <X size={15} />
            </button>
            {focusedPad && (
              <>
                <div className="graph-focus__kind">{t(TYPE_LABEL_KEYS[focusedPad.type] || 'command.typeDocument')}</div>
                <h3>{focusedPad.label}</h3>
                {(focusedPad.tags || []).length > 0 && (
                  <div className="graph-focus__tags">
                    {(focusedPad.tags || []).map(tag => <span key={tag}>{tag}</span>)}
                  </div>
                )}
                <button
                  className="graph-focus__open"
                  onClick={() => { onSelectPad(focusedPad.id); onClose(); }}
                >
                  {t('graph.openPad')} <ArrowUpRight size={14} />
                </button>
                {pinnedIds.has(focusedPad.id) && (
                  <button
                    className="graph-focus__unpin"
                    onClick={() => unpinPad(focusedPad.id)}
                    title={t('graph.pinnedHint')}
                  >
                    {t('graph.unpin')}
                  </button>
                )}
                <div className="graph-focus__section">
                  {t('graph.neighbours', { count: neighbours.length })}
                </div>
                {neighbours.length === 0 && <p className="graph-focus__empty">{t('graph.noNeighbours')}</p>}
                <ul className="graph-focus__list">
                  {neighbours.map(node => (
                    <li key={node.id}>
                      <button onClick={() => focusPad(node.id)}>{node.label}</button>
                    </li>
                  ))}
                </ul>
              </>
            )}
            {focusedConcept && (
              <>
                <div className="graph-focus__kind">
                  {focusedConcept.kind === 'tag'
                    ? t('graph.conceptTag')
                    : focusedConcept.kind === 'content'
                      ? t('graph.conceptContent')
                      : t('graph.conceptTerm')}
                </div>
                <h3>{focusedConcept.label}</h3>
                <p className="graph-focus__empty">
                  {focusedConcept.kind === 'content'
                    ? t('graph.conceptContentWhy', {
                        label: focusedConcept.label,
                        count: focusedConcept.count,
                      })
                    : t('graph.conceptMembers', { count: focusedConcept.count })}
                </p>
                <ul className="graph-focus__list">
                  {conceptMembers.map(node => (
                    <li key={node.id}>
                      <button onClick={() => focusPad(node.id)}>{node.label}</button>
                    </li>
                  ))}
                </ul>
              </>
            )}
            {focusedCluster && (
              <>
                <div className="graph-focus__kind">{t('graph.clusterKind')}</div>
                <h3>{focusedCluster.label ?? t('graph.unlinked')}</h3>
                <p className="graph-focus__empty">
                  {t('graph.clusterMembers', { count: focusedCluster.count })}
                </p>
              </>
            )}
          </aside>
        )}
      </div>

      {tooltip && (
        <div className="graph-tooltip" style={{ left: tooltip.x, top: tooltip.y }}>
          {tooltip.label}
        </div>
      )}
    </div>
  );
};

export default GraphView;
