import React, { useState, useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import {
  X, Plus, FileText, Search, Grid2X2, Layers, Link as LinkIcon, PenTool,
  Kanban, GanttChart, Sigma, Database, List, SlidersHorizontal, Clock3, Bookmark,
} from 'lucide-react';
import { Tab } from '../hooks/usePadTabs';
import { CANVAS_TEMPLATES, CanvasTemplate } from '../constants/templates';
import { cardTint } from '../lib/cardTint';
import './Dashboard.scss';
import { pressable } from '../lib/a11y';
import { Button, IconButton, Input, EmptyState, Skeleton, Select, useToast } from './primitives';
import { apiFetch } from '../api/client';

interface Props {
  initialView?: 'pads' | 'templates' | 'favorites';
  leftOffset?: number;
  tabs: Tab[];
  folders?: string[];
  selectedTabId: string;
  onSelectPad: (padId: string) => void;
  /** Ouvre la modale unifiée d'ajout (Ingérer / Créer). Remplace les
   *  anciens boutons Nouveau canvas / Nouveau document. */
  onUnifiedAdd: () => void;
  onCreateFromTemplate?: (template: CanvasTemplate) => void;
  onClose: () => void;
}

type SortKey = 'updated' | 'created' | 'name' | 'type';
type StatusFilter = 'all' | 'ready' | 'empty' | 'saved';
type LayoutMode = 'grid' | 'list';

const allTags = (tabs: Tab[]): string[] =>
  Array.from(new Set(tabs.flatMap(t => t.tags || []).filter(tag => tag !== 'read-later'))).sort();

// TYPE_LABELS is now built dynamically using t() inside the component

/** GitHub-style activity heatmap: one cell per day, last 26 weeks. */
const ActivityHeatmap: React.FC = () => {
  const { t } = useTranslation();
  const [counts, setCounts] = useState<Record<string, number> | null>(null);

  useEffect(() => {
    apiFetch('/api/pad/activity')
      .then(r => r.json())
      .then(d => setCounts(d.counts || {}))
      .catch(() => setCounts({}));
  }, []);

  if (!counts) return <Skeleton width={26 * 13} height={7 * 13} />;

  const WEEKS = 26;
  const today = new Date();
  // Start on the Monday WEEKS-1 weeks back
  const start = new Date(today);
  start.setDate(start.getDate() - start.getDay() + 1 - (WEEKS - 1) * 7);
  const level = (n: number) => (n === 0 ? 0 : n <= 2 ? 1 : n <= 5 ? 2 : n <= 10 ? 3 : 4);

  const weeks: { date: string; n: number; future: boolean }[][] = [];
  const cursor = new Date(start);
  for (let w = 0; w < WEEKS; w++) {
    const days: { date: string; n: number; future: boolean }[] = [];
    for (let d = 0; d < 7; d++) {
      const iso = cursor.toISOString().slice(0, 10);
      days.push({ date: iso, n: counts[iso] || 0, future: cursor > today });
      cursor.setDate(cursor.getDate() + 1);
    }
    weeks.push(days);
  }

  return (
    <div className="dashboard__heatmap" title={t('dashboard.heatmapTitle')}>
      {weeks.map((week, wi) => (
        <div key={wi} className="dashboard__heatmap-col">
          {week.map(day => (
            <div
              key={day.date}
              className={`dashboard__heatmap-cell${day.future ? ' future' : ` l${level(day.n)}`}`}
              title={`${day.date} — ${day.n} ${t('dashboard.heatmapEdits')}`}
            />
          ))}
        </div>
      ))}
    </div>
  );
};

const Dashboard: React.FC<Props> = ({
  initialView = 'pads',
  tabs,
  folders = [],
  selectedTabId,
  onSelectPad,
  onUnifiedAdd,
  onCreateFromTemplate,
  onClose,
  leftOffset = 0,
}) => {
  const { t, i18n } = useTranslation();
  const { toast } = useToast();
  const typeLabels: Record<string, string> = {
    canvas: t('dashboard.typeCanvas'),
    document: t('dashboard.typeDocument'),
    kanban: t('dashboard.typeKanban'),
    gantt: t('dashboard.typeGantt'),
    latex: t('dashboard.typeLatex'),
    database: t('dashboard.typeDatabase'),
  };
  const [query, setQuery] = useState('');
  const [sortKey, setSortKey] = useState<SortKey>('updated');
  const [activeView, setActiveView] = useState<'pads' | 'templates'>(initialView === 'templates' ? 'templates' : 'pads');
  const [activeTag, setActiveTag] = useState<string | null>(null);
  const [typeFilter, setTypeFilter] = useState('all');
  const [folderFilter, setFolderFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState<StatusFilter>(initialView === 'favorites' ? 'saved' : 'all');
  const [layoutMode, setLayoutMode] = useState<LayoutMode>('grid');
  const [tagsExpanded, setTagsExpanded] = useState(false);
  const [previews, setPreviews] = useState<Record<string, string>>({});
  const [contentImages, setContentImages] = useState<Record<string, string>>({});
  const [emptyPadIds, setEmptyPadIds] = useState<Set<string>>(new Set());
  const [previewsLoading, setPreviewsLoading] = useState(true);
  const searchRef = useRef<HTMLInputElement>(null);
  // Toggle Text ⇄ AI dans la barre de recherche — le geste Recall qui
  // bascule la même input entre plein-texte (matching titre) et sémantique
  // (embedding + KNN sur le RAG). Persisté en localStorage pour rester
  // sur le mode que l'utilisateur préfère d'une session à l'autre.
  const [searchMode, setSearchMode] = useState<'text' | 'ai'>(
    () => (localStorage.getItem('alcove-search-mode') as 'text' | 'ai') || 'text',
  );
  const [aiHits, setAiHits] = useState<Set<string> | null>(null);
  const [aiSearching, setAiSearching] = useState(false);
  useEffect(() => {
    localStorage.setItem('alcove-search-mode', searchMode);
  }, [searchMode]);
  // Debounced semantic search — l'embed + KNN prend ~200-500 ms, on ne
  // veut pas déclencher à chaque keystroke ; 350 ms est le sweet spot
  // où le résultat arrive juste après la pause de frappe.
  useEffect(() => {
    if (searchMode !== 'ai' || query.trim().length < 3) {
      setAiHits(null);
      setAiSearching(false);
      return;
    }
    const q = query.trim();
    setAiSearching(true);
    const handle = setTimeout(async () => {
      try {
        const { searchRag } = await import('../lib/rag');
        const results = await searchRag(q, 30);
        setAiHits(new Set(results.map(r => r.pad_id)));
      } catch {
        setAiHits(new Set());
        toast({ message: t('dashboard.aiSearchError'), tone: 'error' });
      } finally {
        setAiSearching(false);
      }
    }, 350);
    return () => clearTimeout(handle);
  }, [query, searchMode]);

  useEffect(() => {
    searchRef.current?.focus();
  }, []);

  useEffect(() => {
    setActiveView(initialView === 'templates' ? 'templates' : 'pads');
    if (initialView === 'favorites') setStatusFilter('saved');
    else if (statusFilter === 'saved') setStatusFilter('all');
  // statusFilter is deliberately excluded: navigation is the source of truth here.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialView]);

  // Close on Escape
  useEffect(() => {
    const handler = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [onClose]);

  // One batched request instead of one DB-backed fetch per document. The old
  // fan-out was enough to exhaust PostgreSQL on a real Recall-sized library.
  useEffect(() => {
    apiFetch('/api/pad/previews', { credentials: 'include' })
      .then(r => { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
      .then(data => {
        const next: Record<string, string> = {};
        Object.entries(data.previews || {}).forEach(([id, value]) => {
          const cleaned = String(value || '')
            // Retire les commentaires HTML (blocs alcove:video etc.)
            .replace(/<!--[\s\S]*?-->/g, '')
            // Retire les callouts blockquote entiers (>...) — souvent la
            // note "Source" injectée par AddFromLink en tête de digest.
            .replace(/^>.*$/gm, '')
            // Titres, gras, italiques, code, ancres wiki
            .replace(/^#{1,6}\s+/gm, '')
            .replace(/\*\*(.*?)\*\*/g, '$1')
            .replace(/`([^`]+)`/g, '$1')
            .replace(/\[\[([^\]|]+)(?:\|[^\]]+)?\]\]/g, '$1')
            .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
            // Emojis/markers noise
            .replace(/[👤📅🔗📋✨📚🎬📄🎥🧠]/g, '')
            // Séparateurs et sauts de ligne multiples
            .replace(/\n{2,}/g, ' · ')
            .replace(/^-{3,}$/gm, '')
            .replace(/\s+/g, ' ')
            .trim();
          next[id] = cleaned.slice(0, 160);
        });
        setPreviews(next);
        setContentImages(data.images || {});
        setEmptyPadIds(new Set(data.empty || []));
      })
      .catch(() => toast({ message: t('dashboard.previewsError'), tone: 'error' }))
      .finally(() => setPreviewsLoading(false));
  }, [tabs.length]);

  const sorted = [...tabs].sort((a, b) => {
    if (sortKey === 'name') return a.title.localeCompare(b.title);
    if (sortKey === 'type') return (a.padType || 'canvas').localeCompare(b.padType || 'canvas');
    if (sortKey === 'created') return new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime();
    return new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime();
  });

  const filtered = sorted.filter(t => {
    // AI mode : le filter passe uniquement par l'ID renvoyé par le RAG.
    // Si aiHits est null (chargement en cours ou moins de 3 caractères)
    // on tombe sur le comportement text pour ne pas afficher un vide
    // trompeur pendant le debounce.
    const matchesQuery = !query.trim()
      ? true
      : searchMode === 'ai' && aiHits
        ? aiHits.has(t.id)
        : t.title.toLowerCase().includes(query.toLowerCase());
    const matchesTag = !activeTag || (t.tags || []).includes(activeTag);
    const matchesType = typeFilter === 'all' || (t.padType || 'canvas') === typeFilter;
    const matchesFolder = folderFilter === 'all' || (folderFilter === '__none' ? !t.folder : t.folder === folderFilter);
    const matchesStatus = statusFilter === 'all'
      || (statusFilter === 'empty' && emptyPadIds.has(t.id))
      || (statusFilter === 'ready' && !emptyPadIds.has(t.id))
      || (statusFilter === 'saved' && (t.tags || []).includes('read-later'));
    return matchesQuery && matchesTag && matchesType && matchesFolder && matchesStatus;
  });

  const tagList = allTags(tabs);
  const folderList = Array.from(new Set([...folders, ...(tabs.map(t => t.folder).filter(Boolean) as string[])])).sort();
  const resumeTabs = [...tabs]
    .filter(t => !emptyPadIds.has(t.id))
    .sort((a, b) => {
      const aSaved = (a.tags || []).includes('read-later') ? 1 : 0;
      const bSaved = (b.tags || []).includes('read-later') ? 1 : 0;
      return bSaved - aSaved || new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime();
    })
    .slice(0, 3);

  const handleSelect = (id: string) => {
    onSelectPad(id);
    onClose();
  };

  const formatDate = (iso: string) => {
    const d = new Date(iso);
    return d.toLocaleDateString(i18n.language, { day: '2-digit', month: 'short', year: 'numeric' });
  };

  /** Label de section pour une date : "Aujourd'hui" / "Hier" / date longue.
   *  L'année n'apparaît que si elle diffère de l'année courante — on garde
   *  les titres courts pour l'année en cours (le cas majoritaire). */
  const sectionLabel = (iso: string): string => {
    const d = new Date(iso + 'T00:00:00');
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const y = new Date(today); y.setDate(y.getDate() - 1);
    if (d.getTime() === today.getTime()) return t('dashboard.today');
    if (d.getTime() === y.getTime()) return t('dashboard.yesterday');
    const sameYear = d.getFullYear() === today.getFullYear();
    return d.toLocaleDateString(i18n.language, sameYear
      ? { weekday: 'long', day: 'numeric', month: 'long' }
      : { day: 'numeric', month: 'long', year: 'numeric' });
  };

  /** Regroupe la liste filtrée par jour (YYYY-MM-DD extrait du champ de tri
   *  actif). Retourne un tableau d'entrées [dateISO, tabs[]] ordonnées par
   *  date décroissante — la même que la sort actuelle. Skipé pour les tris
   *  name/type (le grouping par date n'a alors aucun sens). */
  const groupedByDate = (): [string, Tab[]][] => {
    const dateField = (t: Tab) => (sortKey === 'created' ? t.createdAt : t.updatedAt);
    const map = new Map<string, Tab[]>();
    for (const tab of filtered) {
      const iso = dateField(tab).slice(0, 10);
      if (!map.has(iso)) map.set(iso, []);
      map.get(iso)!.push(tab);
    }
    return Array.from(map.entries());
  };
  const useDateGrouping = sortKey === 'updated' || sortKey === 'created';

  /** Icône dominante par type de pad — grosse silhouette au centre du
   *  thumb quand aucune image n'a été extraite. Chaque type garde une
   *  identité visuelle même sans cover : canvas dessine, kanban range,
   *  gantt planifie, latex calcule. */
  const iconForType = (padType?: string, size?: number): React.ReactNode => {
    const props = size ? { size } : {};
    switch (padType) {
      case 'canvas':   return <PenTool {...props} />;
      case 'kanban':   return <Kanban {...props} />;
      case 'gantt':    return <GanttChart {...props} />;
      case 'latex':    return <Sigma {...props} />;
      case 'database': return <Database {...props} />;
      case 'document':
      default:         return <FileText {...props} />;
    }
  };

  /** Rendu d'une carte de pad. Le thumb domine visuellement — soit une
   *  image extraite (YouTube, OG, PDF cover), soit un gradient au tint
   *  de la carte avec l'icône type au centre. Le type de pad passe en
   *  overlay coin sur le thumb, plus en bannière au-dessus qui volait
   *  l'attention pour rien. */
  const renderCard = (tab: Tab) => {
    const typeLabel = (typeLabels as Record<string, string>)[tab.padType || 'canvas']
      || (tab.padType || 'canvas');
    let sourceHost = '';
    if (tab.sourceUrl) {
      try { sourceHost = new URL(tab.sourceUrl).hostname.replace(/^www\./, ''); } catch {}
    }
    const fav = sourceHost ? `https://www.google.com/s2/favicons?domain=${sourceHost}&sz=32` : '';
    const preview = tab.padType === 'document' ? previews[tab.id] : '';
    const coverUrl = tab.thumbnailUrl || contentImages[tab.id];
    return (
      <button
        key={tab.id}
        className={`dashboard__card ${selectedTabId === tab.id ? 'active' : ''} ${tab.isScratch ? 'scratch' : ''} ${emptyPadIds.has(tab.id) ? 'empty' : ''}`}
        style={{ '--card-tint': cardTint(tab.id) } as React.CSSProperties}
        onClick={() => handleSelect(tab.id)}
      >
        <div className={`dashboard__card-thumb ${coverUrl ? 'dashboard__card-thumb--cover' : 'dashboard__card-thumb--iconic'}`}>
          {coverUrl ? (
            <>
              <span className="dashboard__card-cover-fallback">{iconForType(tab.padType)}</span>
              <img src={coverUrl} alt="" loading="lazy" referrerPolicy="no-referrer" onError={(e) => { (e.currentTarget as HTMLImageElement).style.display = 'none'; }} />
            </>
          ) : (
            iconForType(tab.padType)
          )}
          <span className="dashboard__card-type">
            {iconForType(tab.padType, 11)}
            {typeLabel}
          </span>
          {tab.isScratch && <span className="dashboard__card-scratch">{t('dashboard.scratchBadge')}</span>}
          {(tab.tags || []).includes('read-later') && <span className="dashboard__card-saved" title={t('dashboard.savedBadgeTitle')}><Bookmark size={13} fill="currentColor" /></span>}
        </div>
        <div className="dashboard__card-body">
          {sourceHost && (
            <div className="dashboard__card-source">
              {fav && (
                <img
                  className="dashboard__card-source-fav"
                  src={fav}
                  alt=""
                  loading="lazy"
                  referrerPolicy="no-referrer"
                  onError={(e) => { (e.currentTarget as HTMLImageElement).style.visibility = 'hidden'; }}
                />
              )}
              <span className="dashboard__card-source-host">{sourceHost}</span>
            </div>
          )}
          <div className="dashboard__card-title">{tab.title}</div>
          {preview && (
            <div className="dashboard__card-preview">{preview}</div>
          )}
          {emptyPadIds.has(tab.id) && (
            <div className="dashboard__card-empty">{t('dashboard.emptyDocumentHint')}</div>
          )}
          {(tab.tags || []).some(tag => tag !== 'read-later') && (
            <div className="dashboard__card-tags">
              {(tab.tags || []).filter(tag => tag !== 'read-later').slice(0, 4).map(tag => (
                <span
                  key={tag}
                  className="dashboard__card-tag"
                  onClick={e => { e.stopPropagation(); setActiveTag(t => t === tag ? null : tag); }}
                  {...pressable(() => setActiveTag(t => t === tag ? null : tag))}
                  aria-pressed={activeTag === tag}
                  title={t('dashboard.filterByTag', { tag })}
                >{tag}</span>
              ))}
            </div>
          )}
          <div className="dashboard__card-meta">{formatDate(tab.updatedAt)}</div>
        </div>
      </button>
    );
  };

  return (
    <div className="dashboard-overlay" style={{ left: leftOffset }}>
      <div className="dashboard" role="main" aria-labelledby="dashboard-title">
        {/* Header */}
        <div className="dashboard__header">
          <div className="dashboard__title" id="dashboard-title">
            <span className="dashboard__brand-mark"><LinkIcon size={17} /></span>
            <span>
              <strong>Alcove</strong>
              <small>{t('dashboard.tagline')}</small>
            </span>
          </div>
          <div className="dashboard__actions">
            <div className="dashboard__tabs">
              <Button variant="ghost" size="sm" className={`dashboard__tab-btn ${activeView === 'pads' ? 'active' : ''}`} onClick={() => setActiveView('pads')} aria-pressed={activeView === 'pads'}>
                <Grid2X2 size={14} /> {t('dashboard.pads')}
              </Button>
              <Button variant="ghost" size="sm" className={`dashboard__tab-btn ${activeView === 'templates' ? 'active' : ''}`} onClick={() => setActiveView('templates')} aria-pressed={activeView === 'templates'}>
                <Layers size={14} /> {t('dashboard.templates')}
              </Button>
            </div>
            <Button size="sm" onClick={onUnifiedAdd} title={t('dashboard.addTitle')}>
              <Plus size={14} /> {t('dashboard.add')}
            </Button>
            <IconButton label={t('dashboard.close')} className="dashboard__close" onClick={onClose}><X size={18} /></IconButton>
          </div>
        </div>

        {/* Templates view */}
        {activeView === 'templates' && (
          <div className="dashboard__templates">
            <div className="dashboard__templates-label">{t('dashboard.newFromTemplate')}</div>
            <div className="dashboard__templates-grid">
              {CANVAS_TEMPLATES.map(tmpl => (
                <button
                  key={tmpl.id}
                  className="dashboard__template-card"
                  onClick={() => onCreateFromTemplate?.(tmpl)}
                >
                  <span className="dashboard__template-emoji">{tmpl.emoji}</span>
                  <span className="dashboard__template-name">{tmpl.name}</span>
                  <span className="dashboard__template-desc">{tmpl.description}</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Search + Sort + Grid */}
        {activeView === 'pads' && (
          <>
            <div className="dashboard__capture">
              <div>
                <strong>{t('dashboard.captureTitle')}</strong>
                <span>{t('dashboard.captureDescription')}</span>
              </div>
              <Button onClick={onUnifiedAdd}><Plus size={16} /> {t('dashboard.addSource')}</Button>
            </div>
            <div className="dashboard__controls">
              <div className="dashboard__search-wrap">
                <Search size={14} className="dashboard__search-icon" />
                <Input
                  ref={searchRef}
                  className="dashboard__search"
                  placeholder={searchMode === 'ai' ? t('search.aiPlaceholder') : t('search.placeholder')}
                  value={query}
                  onChange={e => setQuery(e.target.value)}
                />
                <div className="dashboard__search-mode" role="tablist" aria-label={t('search.mode')}>
                  <Button variant="ghost" size="sm"
                    className={`dashboard__search-mode-btn ${searchMode === 'text' ? 'active' : ''}`}
                    onClick={() => setSearchMode('text')}
                    role="tab"
                    aria-selected={searchMode === 'text'}
                    title={t('search.textTooltip')}
                  >{t('search.text')}</Button>
                  <Button variant="ghost" size="sm"
                    className={`dashboard__search-mode-btn ${searchMode === 'ai' ? 'active' : ''}`}
                    onClick={() => setSearchMode('ai')}
                    role="tab"
                    aria-selected={searchMode === 'ai'}
                    title={t('search.aiTooltip')}
                  >{t('search.ai')}{aiSearching ? '…' : ''}</Button>
                </div>
              </div>
              <div className="dashboard__sort">
                <Select size="sm" value={sortKey} onChange={value => setSortKey(value as SortKey)} aria-label={t('dashboard.sortLabel')} options={[
                  { value: 'updated', label: t('dashboard.sortUpdatedRecent') },
                  { value: 'created', label: t('dashboard.sortCreatedRecent') },
                  { value: 'name', label: t('dashboard.sort.name') },
                  { value: 'type', label: t('dashboard.sort.type') },
                ]} />
                <IconButton size="sm" label={t('dashboard.layoutGrid')} className={layoutMode === 'grid' ? 'active' : ''} onClick={() => setLayoutMode('grid')} aria-pressed={layoutMode === 'grid'}><Grid2X2 size={14} /></IconButton>
                <IconButton size="sm" label={t('dashboard.layoutList')} className={layoutMode === 'list' ? 'active' : ''} onClick={() => setLayoutMode('list')} aria-pressed={layoutMode === 'list'}><List size={14} /></IconButton>
              </div>
            </div>
            <div className="dashboard__filters">
              <span><SlidersHorizontal size={13} /> {t('dashboard.filter')}</span>
              <Select size="sm" value={typeFilter} onChange={setTypeFilter} aria-label={t('dashboard.filterTypeLabel')} options={[
                { value: 'all', label: t('dashboard.filterTypeAll') },
                { value: 'document', label: t('dashboard.filterTypeDocuments') },
                { value: 'canvas', label: t('dashboard.typeCanvas') },
                { value: 'kanban', label: t('dashboard.typeKanban') },
                { value: 'gantt', label: t('dashboard.typeGantt') },
                { value: 'latex', label: t('dashboard.typeLatex') },
                { value: 'database', label: t('dashboard.filterTypeDatabases') },
              ]} />
              <Select size="sm" value={folderFilter} onChange={setFolderFilter} aria-label={t('dashboard.filterFolderLabel')} options={[
                { value: 'all', label: t('dashboard.filterFolderAll') },
                { value: '__none', label: t('dashboard.filterFolderNone') },
                ...folderList.map(folder => ({ value: folder, label: folder })),
              ]} />
              <Select size="sm" value={statusFilter} onChange={value => setStatusFilter(value as StatusFilter)} aria-label={t('dashboard.filterStatusLabel')} options={[
                { value: 'all', label: t('dashboard.filterStatusAll') },
                { value: 'ready', label: t('dashboard.filterStatusReady') },
                { value: 'empty', label: t('dashboard.filterStatusEmpty') },
                { value: 'saved', label: t('dashboard.filterStatusSaved') },
              ]} />
              {(typeFilter !== 'all' || folderFilter !== 'all' || statusFilter !== 'all' || activeTag) && <Button variant="ghost" size="sm" onClick={() => { setTypeFilter('all'); setFolderFilter('all'); setStatusFilter('all'); setActiveTag(null); }}>{t('dashboard.resetFilters')}</Button>}
            </div>
            {tagList.length > 0 && (
              <div className="dashboard__tag-filter">
                <Button variant="ghost" size="sm"
                  className={`dashboard__tag-chip ${!activeTag ? 'active' : ''}`}
                  onClick={() => setActiveTag(null)}
                >{t('sidebar.files')}</Button>
                {(tagsExpanded ? tagList : tagList.slice(0, 12)).map(tag => (
                  <Button variant="ghost" size="sm"
                    key={tag}
                    className={`dashboard__tag-chip ${activeTag === tag ? 'active' : ''}`}
                    onClick={() => setActiveTag(t => t === tag ? null : tag)}
                  >#{tag}</Button>
                ))}
                {tagList.length > 12 && (
                  <Button variant="ghost" size="sm" className="dashboard__tag-chip" onClick={() => setTagsExpanded(v => !v)} aria-expanded={tagsExpanded}>
                    {tagsExpanded ? t('dashboard.tagsCollapse') : `+${tagList.length - 12}`}
                  </Button>
                )}
              </div>
            )}
            <div className="dashboard__library">
              {!query && typeFilter === 'all' && folderFilter === 'all' && statusFilter === 'all' && !activeTag && resumeTabs.length > 0 && (
                <section className="dashboard__resume">
                  <div className="dashboard__resume-head"><span><Clock3 size={15} /> {t('dashboard.resumeTitle')}</span><small>{t('dashboard.resumeSubtitle')}</small></div>
                  <div className="dashboard__grid dashboard__grid--resume">{resumeTabs.map(tab => renderCard(tab))}</div>
                </section>
              )}
              {previewsLoading && filtered.length > 0 && (
                <div className="dashboard__grid" aria-busy="true">
                  {[0, 1, 2].map(i => <Skeleton key={i} height={180} />)}
                </div>
              )}
              {filtered.length === 0 && (
                <EmptyState
                  icon={<Search size={20} />}
                  title={t('search.noResults')}
                  description={query ? t('dashboard.quotedQuery', { query }) : undefined}
                  action={query ? <Button variant="ghost" size="sm" onClick={() => setQuery('')}>{t('dashboard.clearSearch')}</Button> : undefined}
                />
              )}
              {filtered.length > 0 && useDateGrouping && groupedByDate().map(([iso, group]) => (
                <section key={iso} className="dashboard__section">
                  <h3 className="dashboard__section-head">
                    <span className="dashboard__section-label">{sectionLabel(iso)}</span>
                    <span className="dashboard__section-count">{group.length}</span>
                  </h3>
                  <div className={`dashboard__grid${layoutMode === 'list' ? ' dashboard__grid--list' : ''}`}>
                    {group.map(tab => renderCard(tab))}
                  </div>
                </section>
              ))}
              {filtered.length > 0 && !useDateGrouping && (
                <div className={`dashboard__grid dashboard__grid--flat${layoutMode === 'list' ? ' dashboard__grid--list' : ''}`}>
                  {filtered.map(tab => renderCard(tab))}
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
};

export default Dashboard;
