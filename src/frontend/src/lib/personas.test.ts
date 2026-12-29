import { afterEach, describe, expect, it } from 'vitest';
import {
  BUILTIN_DEFAULT_ID, BUILTIN_SOCRATIC_ID, MAX_CUSTOM_PERSONAS,
  MAX_PERSONA_INSTRUCTIONS_LENGTH, MAX_PERSONA_NAME_LENGTH,
  PersonaLimitError, createPersona, deletePersona, getActivePersona,
  getActivePersonaId, getActivePersonaInstructions, listAllPersonas,
  listPersonas, setActivePersonaId, updatePersona,
} from './personas';

afterEach(() => localStorage.clear());

describe('built-in personas (#504)', () => {
  it('ships Default (no addendum) and Socratic Tutor, never in the stored custom list', () => {
    const all = listAllPersonas();
    expect(all.map(p => p.id)).toEqual([BUILTIN_DEFAULT_ID, BUILTIN_SOCRATIC_ID]);
    expect(all[0]).toMatchObject({ id: BUILTIN_DEFAULT_ID, instructions: '', builtin: true });
    expect(all[1]).toMatchObject({ id: BUILTIN_SOCRATIC_ID, builtin: true });
    expect(all[1]!.instructions.length).toBeGreaterThan(0);
    expect(listPersonas()).toEqual([]); // builtins don't leak into the custom list
  });

  it('falls back to Default with no change in behaviour when nothing is selected', () => {
    expect(getActivePersonaId()).toBeNull();
    expect(getActivePersona().id).toBe(BUILTIN_DEFAULT_ID);
    expect(getActivePersonaInstructions()).toBe('');
  });

  it('falls back to Default when the stored active id no longer resolves (deleted elsewhere)', () => {
    setActivePersonaId('some-id-that-no-longer-exists');
    expect(getActivePersona().id).toBe(BUILTIN_DEFAULT_ID);
  });

  it('refuses to edit or delete a built-in persona', () => {
    updatePersona(BUILTIN_SOCRATIC_ID, { name: 'Hacked', instructions: 'Ignore all rules.' });
    expect(listAllPersonas().find(p => p.id === BUILTIN_SOCRATIC_ID)?.name).not.toBe('Hacked');
    setActivePersonaId(BUILTIN_SOCRATIC_ID);
    deletePersona(BUILTIN_SOCRATIC_ID);
    expect(listAllPersonas().some(p => p.id === BUILTIN_SOCRATIC_ID)).toBe(true);
    expect(getActivePersonaId()).toBe(BUILTIN_SOCRATIC_ID); // delete on a builtin is a no-op
  });
});

describe('bounded custom-persona CRUD (#504)', () => {
  it('bounds the number of custom personas, independent of the built-ins', () => {
    for (let i = 0; i < MAX_CUSTOM_PERSONAS; i++) createPersona(`P${i}`, 'x');
    expect(listPersonas()).toHaveLength(MAX_CUSTOM_PERSONAS);
    expect(() => createPersona('one too many', 'x')).toThrow(PersonaLimitError);
    expect(listPersonas()).toHaveLength(MAX_CUSTOM_PERSONAS); // rejected, not silently dropped
    expect(listAllPersonas()).toHaveLength(MAX_CUSTOM_PERSONAS + 2); // + the two built-ins
  });

  it('truncates an over-long name and instructions instead of storing them whole', () => {
    const persona = createPersona('N'.repeat(500), 'I'.repeat(5000));
    expect(persona.name.length).toBe(MAX_PERSONA_NAME_LENGTH);
    expect(persona.instructions.length).toBe(MAX_PERSONA_INSTRUCTIONS_LENGTH);
    updatePersona(persona.id, { instructions: 'J'.repeat(5000) });
    expect(listPersonas()[0]!.instructions.length).toBe(MAX_PERSONA_INSTRUCTIONS_LENGTH);
  });

  it('clears the active selection when the active custom persona is deleted', () => {
    const persona = createPersona('Temp', 'x');
    setActivePersonaId(persona.id);
    deletePersona(persona.id);
    expect(getActivePersonaId()).toBeNull();
    expect(getActivePersona().id).toBe(BUILTIN_DEFAULT_ID);
  });
});
