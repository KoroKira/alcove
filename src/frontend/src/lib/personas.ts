/**
 * Named, reusable chat personas (chantier #17, 2026-08-20 Recall audit;
 * bounded CRUD + built-ins added for issue #504).
 *
 * Alcove already had a single global `customPrompt` (AIPanel's
 * CUSTOM_PROMPT_KEY) — one set of "extra instructions" appended to every
 * conversation. Recall's "+ Add persona" lets a user save several named
 * system-prompt profiles and pick one per conversation. This module
 * generalizes the single custom prompt into a small named list, stored in
 * localStorage (same tier as the old single-prompt key — no backend change,
 * personas are a per-device preference like the model picker already is).
 *
 * #504 scope boundary: a persona's `instructions` are user data appended to
 * the system prompt (lib/rag.ts, after the memory preamble, BEFORE the
 * citation/sourcing rules and the numbered sources) — never a way to widen
 * the chat's source scope, fabricate a source, or skip the no-source
 * refusal. Those guarantees live in lib/rag.ts's prompt assembly and in the
 * deterministic "no source → refuse" path, which never even calls the
 * model: a persona cannot touch either. See rag.test.ts's "personas #504"
 * suite for the proof (same dummy question, Default vs Socratic Tutor,
 * identical citations and identical refusal).
 *
 * Migration: on first read, if the old single CUSTOM_PROMPT_KEY has content
 * and the new list is empty, it's wrapped into one persona so existing
 * users don't lose their instructions silently.
 */
import i18n from '../i18n';

export interface Persona {
  id: string;
  name: string;
  instructions: string;
  /** Built-in personas (Default, Socratic Tutor) ship with Alcove: never
   * persisted, never counted against the cap, and not editable or
   * deletable — simpler than a per-persona permission model, and the
   * built-in wording is reviewed copy, not something to drift via the
   * editor (#504). */
  builtin?: boolean;
}

const PERSONAS_KEY = 'alcove-ai-personas';
const ACTIVE_PERSONA_KEY = 'alcove-ai-active-persona';
const LEGACY_CUSTOM_PROMPT_KEY = 'alcove-ai-custom-prompt';

// Bounded like every other user-owned list in Alcove (tags #491, folders):
// a persona's instructions are user data appended to the system prompt,
// never a way to grow the stored list or the prompt without limit (#504).
export const MAX_CUSTOM_PERSONAS = 20;
export const MAX_PERSONA_NAME_LENGTH = 40;
export const MAX_PERSONA_INSTRUCTIONS_LENGTH = 2000;

export const BUILTIN_DEFAULT_ID = 'builtin-default';
export const BUILTIN_SOCRATIC_ID = 'builtin-socratic';

/** Thrown by createPersona() once the caller already owns
 * MAX_CUSTOM_PERSONAS personas — never a silent drop. */
export class PersonaLimitError extends Error {
  constructor() {
    super(`Cannot create more than ${MAX_CUSTOM_PERSONAS} personas`);
    this.name = 'PersonaLimitError';
  }
}

/** The two personas Alcove ships with (#504): Default (today's unchanged
 * behaviour, no addendum) and Socratic Tutor (asks guiding questions
 * instead of giving the answer away). Names/instructions are translated
 * live from the active UI language, never stored. */
function builtinPersonas(): Persona[] {
  return [
    { id: BUILTIN_DEFAULT_ID, name: i18n.t('ai.personaDefaultName'), instructions: '', builtin: true },
    {
      id: BUILTIN_SOCRATIC_ID,
      name: i18n.t('ai.personaSocraticName'),
      instructions: i18n.t('ai.personaSocraticInstructions'),
      builtin: true,
    },
  ];
}

function uid(): string {
  return `p-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
}

/** The caller's own personas only (builtins are never stored — see
 * listAllPersonas for the merged list the picker displays). */
export function listPersonas(): Persona[] {
  try {
    const raw = localStorage.getItem(PERSONAS_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) return parsed;
    }
  } catch { /* corrupted storage — fall through to migration/empty */ }

  // One-time migration from the old single custom_prompt.
  const legacy = localStorage.getItem(LEGACY_CUSTOM_PROMPT_KEY);
  if (legacy && legacy.trim()) {
    const migrated: Persona[] = [{
      id: uid(), name: 'Assistant',
      instructions: legacy.trim().slice(0, MAX_PERSONA_INSTRUCTIONS_LENGTH),
    }];
    localStorage.setItem(PERSONAS_KEY, JSON.stringify(migrated));
    return migrated;
  }
  return [];
}

/** Built-ins (Default, Socratic Tutor) followed by the caller's own
 * personas — the list the picker UI shows and selects from. */
export function listAllPersonas(): Persona[] {
  return [...builtinPersonas(), ...listPersonas()];
}

function savePersonas(list: Persona[]): void {
  localStorage.setItem(PERSONAS_KEY, JSON.stringify(list));
}

export function createPersona(name: string, instructions: string): Persona {
  const list = listPersonas();
  if (list.length >= MAX_CUSTOM_PERSONAS) throw new PersonaLimitError();
  const persona: Persona = {
    id: uid(),
    name: (name.trim() || 'Persona').slice(0, MAX_PERSONA_NAME_LENGTH),
    instructions: instructions.trim().slice(0, MAX_PERSONA_INSTRUCTIONS_LENGTH),
  };
  savePersonas([...list, persona]);
  return persona;
}

export function updatePersona(id: string, patch: Partial<Pick<Persona, 'name' | 'instructions'>>): void {
  // Built-ins are never in the stored list, so this is a no-op for them —
  // guarded explicitly rather than relying on that absence (#504).
  if (id === BUILTIN_DEFAULT_ID || id === BUILTIN_SOCRATIC_ID) return;
  const list = listPersonas();
  savePersonas(list.map(p => p.id === id ? {
    ...p,
    ...(patch.name !== undefined ? { name: patch.name.trim().slice(0, MAX_PERSONA_NAME_LENGTH) } : {}),
    ...(patch.instructions !== undefined
      ? { instructions: patch.instructions.trim().slice(0, MAX_PERSONA_INSTRUCTIONS_LENGTH) }
      : {}),
  } : p));
}

export function deletePersona(id: string): void {
  if (id === BUILTIN_DEFAULT_ID || id === BUILTIN_SOCRATIC_ID) return;
  savePersonas(listPersonas().filter(p => p.id !== id));
  if (getActivePersonaId() === id) setActivePersonaId(null);
}

export function getActivePersonaId(): string | null {
  return localStorage.getItem(ACTIVE_PERSONA_KEY);
}

export function setActivePersonaId(id: string | null): void {
  if (id) localStorage.setItem(ACTIVE_PERSONA_KEY, id);
  else localStorage.removeItem(ACTIVE_PERSONA_KEY);
}

/** The currently active persona, resolved against built-ins + custom ones.
 * Always returns a persona (never null/undefined) — #504 requires the
 * active persona to be visible at all times, including the very first
 * visit (no stored selection) and after a selected custom persona was
 * deleted elsewhere: both fall back to the Default built-in, which has
 * empty instructions and so changes nothing versus pre-#504 behaviour. */
export function getActivePersona(): Persona {
  const id = getActivePersonaId();
  const builtins = builtinPersonas();
  const match = [...builtins, ...listPersonas()].find(p => p.id === id);
  return match ?? builtins[0]!;
}

/** The instructions text to append to the system prompt for the currently
 * active persona ('' for Default — no behaviour change). */
export function getActivePersonaInstructions(): string {
  return getActivePersona().instructions;
}
