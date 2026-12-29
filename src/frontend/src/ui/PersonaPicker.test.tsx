import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import PersonaPicker from './PersonaPicker';
import {
  BUILTIN_DEFAULT_ID, BUILTIN_SOCRATIC_ID, MAX_CUSTOM_PERSONAS,
  createPersona, getActivePersonaId,
} from '../lib/personas';

afterEach(() => localStorage.clear());

// Persona names/instructions are translated at the data layer (lib/personas.ts
// imports the real i18n singleton, same pattern as lib/chatTypes.tsx) so a
// saved pad gets real text, not a raw key — the test setup's react-i18next
// mock only covers useTranslation() calls made *inside* components. jsdom's
// default navigator.language ("en-US", no saved choice) resolves the real
// i18n singleton to en in this test environment, so built-in names render
// as their real English strings below; everything PersonaPicker itself
// renders via its own t() (badge, cap message) stays the raw key, per that
// mock.
const DEFAULT_NAME = 'Default';
const SOCRATIC_NAME = 'Socratic Tutor';

describe('PersonaPicker keyboard access', () => {
  it('lets keyboard users pick a persona and go back to the built-in Default', () => {
    const persona = createPersona('Relecteur', 'Relis de façon critique.');
    const onChange = vi.fn();
    render(<PersonaPicker onChange={onChange} />);
    fireEvent.click(screen.getAllByRole('button')[0]!);          // open the dropdown

    const item = screen.getByRole('button', { name: /Relecteur/ });
    expect(item).toHaveAttribute('tabindex', '0');
    item.focus();
    fireEvent.keyDown(item, { key: 'Enter' });
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ id: persona.id }));
    expect(getActivePersonaId()).toBe(persona.id);

    fireEvent.click(screen.getAllByRole('button')[0]!);          // reopen
    const builtinDefault = screen.getByRole('button', { name: new RegExp(DEFAULT_NAME) });
    builtinDefault.focus();
    fireEvent.keyDown(builtinDefault, { key: ' ' });
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ id: BUILTIN_DEFAULT_ID }));
    expect(getActivePersonaId()).toBe(BUILTIN_DEFAULT_ID);
  });
});

describe('PersonaPicker built-ins (#504)', () => {
  it('always shows a persona name, defaulting to the built-in Default with no selection stored', () => {
    render(<PersonaPicker />);
    expect(screen.getByTitle('ai.personaTitle')).toHaveTextContent(DEFAULT_NAME);
  });

  it('lists Default and Socratic Tutor with no edit/delete action', () => {
    const { container } = render(<PersonaPicker />);
    fireEvent.click(screen.getAllByRole('button')[0]!);
    // Scoped to the menu: the trigger also reads "Défaut" while that
    // persona is active, which would otherwise make the query ambiguous.
    const menu = within(container.querySelector('.persona-picker__menu')!);
    expect(menu.getByRole('button', { name: new RegExp(DEFAULT_NAME) })).toBeInTheDocument();
    expect(menu.getByRole('button', { name: new RegExp(SOCRATIC_NAME) })).toBeInTheDocument();
    // Built-ins carry the "built-in" badge (own component t(), raw key in
    // tests) and no pencil/trash action.
    expect(menu.getAllByText('ai.personaBuiltin')).toHaveLength(2);
    expect(menu.queryByTitle('ai.personaEdit')).not.toBeInTheDocument();
    expect(menu.queryByTitle('ai.personaDelete')).not.toBeInTheDocument();
  });

  it('switches to the Socratic Tutor and back without losing the Default option', () => {
    const onChange = vi.fn();
    render(<PersonaPicker onChange={onChange} />);
    fireEvent.click(screen.getAllByRole('button')[0]!);
    fireEvent.click(screen.getByRole('button', { name: new RegExp(SOCRATIC_NAME) }));
    expect(getActivePersonaId()).toBe(BUILTIN_SOCRATIC_ID);
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ id: BUILTIN_SOCRATIC_ID, builtin: true }));
  });
});

describe('PersonaPicker bounded CRUD (#504)', () => {
  it('rejects creating a persona past MAX_CUSTOM_PERSONAS and keeps the existing ones', () => {
    for (let i = 0; i < MAX_CUSTOM_PERSONAS; i++) createPersona(`P${i}`, 'x');
    render(<PersonaPicker />);
    fireEvent.click(screen.getAllByRole('button')[0]!);
    const addButton = screen.getByRole('button', { name: /ai\.personaAdd/ });
    expect(addButton).toBeDisabled();
    fireEvent.click(addButton);
    expect(screen.queryByPlaceholderText('ai.personaNamePlaceholder')).not.toBeInTheDocument();
  });

  it('falls back to the Default persona when the active custom one is deleted', () => {
    const persona = createPersona('Temporaire', 'x');
    const onChange = vi.fn();
    render(<PersonaPicker onChange={onChange} />);
    fireEvent.click(screen.getAllByRole('button')[0]!);
    fireEvent.click(screen.getByRole('button', { name: /Temporaire/ }));
    expect(getActivePersonaId()).toBe(persona.id);

    fireEvent.click(screen.getAllByRole('button')[0]!);
    fireEvent.click(screen.getByTitle('ai.personaDelete'));
    expect(getActivePersonaId()).toBe(BUILTIN_DEFAULT_ID);
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ id: BUILTIN_DEFAULT_ID }));
  });
});
