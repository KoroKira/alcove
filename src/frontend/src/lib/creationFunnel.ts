/**
 * Funnel local opt-in de découvrabilité des gestes de création (#344).
 *
 * 100 % local : désactivé par défaut, aucun envoi réseau/serveur/tiers,
 * jamais. Quand l'utilisateur l'active dans Paramètres, seuls des
 * agrégats bornés sont conservés dans le localStorage de ce navigateur :
 * par point d'entrée, compteurs de créations par type, abandons, et
 * somme/nombre de durées (plafonnées) entre l'ouverture d'un
 * dialogue/modale et la création. Aucun journal d'événements bruts,
 * aucune donnée personnelle, aucun contenu ni titre de pad, aucun
 * identifiant utilisateur ou de pad. Voir docs/CREATION_FUNNEL_LOCAL.md.
 */

export const CREATION_FUNNEL_OPTIN_STORAGE = 'alcove_creation_funnel_optin';
export const CREATION_FUNNEL_DATA_STORAGE = 'alcove_creation_funnel_v1';

/** Points d'entrée couverts (liste fermée, bornée). */
export const CREATION_ENTRIES = [
  'dashboard',
  'add-modal',
  'command-palette',
  'template-dialog',
  'sidebar',
  'mobile',
  'keyboard',
] as const;
export type CreationEntry = (typeof CREATION_ENTRIES)[number];

/** Types créés couverts (liste fermée, bornée). */
export const CREATION_TYPES = [
  'drawing',
  'document',
  'kanban',
  'gantt',
  'latex',
  'database',
  'daily',
  'template',
] as const;
export type CreationType = (typeof CREATION_TYPES)[number];

/** Une durée dialogue -> création au-delà de 10 min est plafonnée. */
export const MAX_DURATION_MS = 600_000;
/** Les compteurs saturent au lieu de croître sans borne. */
export const MAX_COUNT = 1_000_000;

export interface CreationEntryAggregate {
  created: Partial<Record<CreationType, number>>;
  abandoned: number;
  durationMsTotal: number;
  durationCount: number;
}

export interface CreationFunnelAggregate {
  v: 1;
  /** Jour (AAAA-MM-JJ) du premier enregistrement, rien de plus précis. */
  sinceDay: string;
  entries: Partial<Record<CreationEntry, CreationEntryAggregate>>;
}

export interface FunnelStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

function defaultStorage(): FunnelStorage | null {
  try {
    return typeof localStorage !== 'undefined' ? localStorage : null;
  } catch {
    return null;
  }
}

const isEntry = (v: unknown): v is CreationEntry =>
  typeof v === 'string' && (CREATION_ENTRIES as readonly string[]).includes(v);
const isType = (v: unknown): v is CreationType =>
  typeof v === 'string' && (CREATION_TYPES as readonly string[]).includes(v);

const clampCount = (v: unknown): number =>
  typeof v === 'number' && Number.isFinite(v)
    ? Math.min(MAX_COUNT, Math.max(0, Math.floor(v)))
    : 0;

export function isCreationFunnelEnabled(storage: FunnelStorage | null = defaultStorage()): boolean {
  if (!storage) return false;
  try {
    return storage.getItem(CREATION_FUNNEL_OPTIN_STORAGE) === '1';
  } catch {
    return false;
  }
}

/**
 * Active/désactive l'opt-in (action explicite de l'utilisateur dans
 * Paramètres). Désactiver retire la clé d'opt-in et arrête tout
 * enregistrement ; l'agrégat déjà présent reste jusqu'à effacement
 * explicite via clearCreationFunnel().
 */
export function setCreationFunnelEnabled(
  enabled: boolean,
  storage: FunnelStorage | null = defaultStorage(),
): void {
  if (!storage) return;
  try {
    if (enabled) storage.setItem(CREATION_FUNNEL_OPTIN_STORAGE, '1');
    else storage.removeItem(CREATION_FUNNEL_OPTIN_STORAGE);
  } catch {
    /* stockage indisponible : rien n'est enregistré */
  }
}

function sanitize(raw: unknown): CreationFunnelAggregate | null {
  if (!raw || typeof raw !== 'object') return null;
  const obj = raw as Record<string, unknown>;
  if (obj.v !== 1 || typeof obj.sinceDay !== 'string') return null;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(obj.sinceDay)) return null;
  const entries: CreationFunnelAggregate['entries'] = {};
  const rawEntries = (obj.entries && typeof obj.entries === 'object'
    ? obj.entries
    : {}) as Record<string, unknown>;
  for (const entry of CREATION_ENTRIES) {
    const r = rawEntries[entry];
    if (!r || typeof r !== 'object') continue;
    const row = r as Record<string, unknown>;
    const created: Partial<Record<CreationType, number>> = {};
    const rawCreated = (row.created && typeof row.created === 'object'
      ? row.created
      : {}) as Record<string, unknown>;
    for (const type of CREATION_TYPES) {
      const n = clampCount(rawCreated[type]);
      if (n > 0) created[type] = n;
    }
    const durationCount = clampCount(row.durationCount);
    entries[entry] = {
      created,
      abandoned: clampCount(row.abandoned),
      durationCount,
      durationMsTotal: Math.min(
        durationCount * MAX_DURATION_MS,
        typeof row.durationMsTotal === 'number' && Number.isFinite(row.durationMsTotal)
          ? Math.max(0, Math.floor(row.durationMsTotal))
          : 0,
      ),
    };
  }
  return { v: 1, sinceDay: obj.sinceDay, entries };
}

export function readCreationFunnel(
  storage: FunnelStorage | null = defaultStorage(),
): CreationFunnelAggregate | null {
  if (!storage) return null;
  try {
    const raw = storage.getItem(CREATION_FUNNEL_DATA_STORAGE);
    if (!raw) return null;
    return sanitize(JSON.parse(raw));
  } catch {
    return null;
  }
}

/** Efface l'agrégat local (le réglage opt-in n'est pas modifié). */
export function clearCreationFunnel(storage: FunnelStorage | null = defaultStorage()): void {
  if (!storage) return;
  try {
    storage.removeItem(CREATION_FUNNEL_DATA_STORAGE);
  } catch {
    /* rien à faire */
  }
}

function today(now: number): string {
  return new Date(now).toISOString().slice(0, 10);
}

function mutate(
  storage: FunnelStorage | null,
  now: number,
  fn: (agg: CreationFunnelAggregate) => void,
): void {
  if (!storage || !isCreationFunnelEnabled(storage)) return;
  try {
    const agg = readCreationFunnel(storage) ?? { v: 1 as const, sinceDay: today(now), entries: {} };
    fn(agg);
    storage.setItem(CREATION_FUNNEL_DATA_STORAGE, JSON.stringify(agg));
  } catch {
    /* stockage plein/indisponible : l'agrégat est simplement perdu */
  }
}

function rowFor(agg: CreationFunnelAggregate, entry: CreationEntry): CreationEntryAggregate {
  let row = agg.entries[entry];
  if (!row) {
    row = { created: {}, abandoned: 0, durationMsTotal: 0, durationCount: 0 };
    agg.entries[entry] = row;
  }
  return row;
}

const bump = (n: number) => Math.min(MAX_COUNT, n + 1);

/**
 * Enregistre une création directe (sans dialogue), ou avec la durée
 * dialogue -> création quand elle est mesurée. Opt-in désactivé,
 * entrée/type hors liste fermée : zéro écriture.
 */
export function recordCreation(
  entry: CreationEntry,
  type: CreationType,
  durationMs?: number,
  storage: FunnelStorage | null = defaultStorage(),
  now: number = Date.now(),
): void {
  if (!isEntry(entry) || !isType(type)) return;
  mutate(storage, now, (agg) => {
    const row = rowFor(agg, entry);
    row.created[type] = bump(row.created[type] ?? 0);
    if (typeof durationMs === 'number' && Number.isFinite(durationMs) && durationMs >= 0) {
      row.durationMsTotal += Math.min(MAX_DURATION_MS, Math.floor(durationMs));
      row.durationCount = bump(row.durationCount);
    }
  });
}

/** Enregistre un abandon (dialogue fermé sans création). */
export function recordAbandon(
  entry: CreationEntry,
  storage: FunnelStorage | null = defaultStorage(),
  now: number = Date.now(),
): void {
  if (!isEntry(entry)) return;
  mutate(storage, now, (agg) => {
    const row = rowFor(agg, entry);
    row.abandoned = bump(row.abandoned);
  });
}

/*
 * Flux dialogue en cours, en mémoire seulement (jamais persisté) :
 * beginCreationFlow à l'ouverture, completeCreationFlow à la création,
 * abandonCreationFlow à la fermeture sans création. Si l'opt-in est
 * désactivé, ces fonctions ne touchent pas au stockage.
 */
let pending: { entry: CreationEntry; startedAt: number } | null = null;

export function beginCreationFlow(entry: CreationEntry, now: number = Date.now()): void {
  if (!isEntry(entry)) return;
  pending = { entry, startedAt: now };
}

/**
 * Termine le flux en cours par une création. Sans flux en cours,
 * `fallbackEntry` est utilisé sans durée (création directe via modale
 * dont l'ouverture n'a pas été instrumentée).
 */
export function completeCreationFlow(
  type: CreationType,
  fallbackEntry: CreationEntry,
  storage: FunnelStorage | null = defaultStorage(),
  now: number = Date.now(),
): void {
  if (pending) {
    const { entry, startedAt } = pending;
    pending = null;
    recordCreation(entry, type, now - startedAt, storage, now);
  } else {
    recordCreation(fallbackEntry, type, undefined, storage, now);
  }
}

/** Ferme le flux en cours sans création : abandon, si un flux existe. */
export function abandonCreationFlow(
  storage: FunnelStorage | null = defaultStorage(),
  now: number = Date.now(),
): void {
  if (!pending) return;
  const { entry } = pending;
  pending = null;
  recordAbandon(entry, storage, now);
}

/** Oublie le flux en cours sans rien enregistrer (changement de surface). */
export function cancelCreationFlow(): void {
  pending = null;
}
