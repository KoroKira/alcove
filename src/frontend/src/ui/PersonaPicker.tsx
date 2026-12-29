/**
 * Compact persona picker for chat surfaces (chantier #17; built-ins + bounded
 * CRUD for #504). Shows the active persona's name as a button; clicking opens
 * a small menu to switch personas (Default, Socratic Tutor, then the
 * caller's own, up to MAX_CUSTOM_PERSONAS) or create/rename/delete a custom
 * one. Built-ins have no edit/delete action. Backed by lib/personas.ts
 * (localStorage).
 */
import React, { useState, useEffect, useRef, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDown, Plus, Check, Pencil, Trash2, User } from 'lucide-react';
import {
  Persona, listAllPersonas, createPersona, updatePersona, deletePersona,
  getActivePersonaId, setActivePersonaId, getActivePersona,
  MAX_CUSTOM_PERSONAS, MAX_PERSONA_NAME_LENGTH, MAX_PERSONA_INSTRUCTIONS_LENGTH,
  PersonaLimitError,
} from '../lib/personas';
import './PersonaPicker.scss';
import { pressable } from '../lib/a11y';

interface Props {
  /** Called whenever the active persona changes. */
  onChange?: (persona: Persona) => void;
}

export default function PersonaPicker({ onChange }: Props) {
  const { t } = useTranslation();
  const [personas, setPersonas] = useState<Persona[]>(() => listAllPersonas());
  const [activeId, setActiveId] = useState<string | null>(() => getActivePersonaId());
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<Persona | null>(null);
  const [draftName, setDraftName] = useState('');
  const [draftInstructions, setDraftInstructions] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [menuStyle, setMenuStyle] = useState<React.CSSProperties | undefined>(undefined);
  const rootRef = useRef<HTMLDivElement>(null);
  const customCount = personas.filter(p => !p.builtin).length;
  const atCap = customCount >= MAX_CUSTOM_PERSONAS;

  useEffect(() => {
    const onClickOutside = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) { setOpen(false); setEditing(null); }
    };
    document.addEventListener('mousedown', onClickOutside);
    return () => document.removeEventListener('mousedown', onClickOutside);
  }, []);

  // getActivePersona() never returns null/undefined (falls back to the
  // Default built-in) — the active persona is always visible (#504).
  const active = personas.find(p => p.id === activeId) ?? getActivePersona();

  const select = useCallback((id: string) => {
    setActiveId(id);
    setActivePersonaId(id);
    const chosen = personas.find(p => p.id === id);
    if (chosen) onChange?.(chosen);
    setOpen(false);
  }, [personas, onChange]);

  const startCreate = () => {
    if (atCap) { setError(t('ai.personaCapReached', { max: MAX_CUSTOM_PERSONAS })); return; }
    setError(null);
    setEditing({ id: '', name: '', instructions: '' });
    setDraftName(''); setDraftInstructions('');
  };
  const startEdit = (p: Persona) => {
    setError(null);
    setEditing(p); setDraftName(p.name); setDraftInstructions(p.instructions);
  };

  const saveDraft = () => {
    if (!draftName.trim()) return;
    try {
      if (editing && editing.id) {
        updatePersona(editing.id, { name: draftName, instructions: draftInstructions });
        setPersonas(listAllPersonas());
      } else {
        const created = createPersona(draftName, draftInstructions);
        setPersonas(listAllPersonas());
        select(created.id);
      }
      setError(null);
      setEditing(null);
    } catch (e) {
      setError(e instanceof PersonaLimitError ? t('ai.personaCapReached', { max: MAX_CUSTOM_PERSONAS }) : t('ai.error'));
    }
  };

  const removePersona = (id: string) => {
    deletePersona(id);
    const refreshed = listAllPersonas();
    setPersonas(refreshed);
    if (activeId === id) {
      const fallback = getActivePersona();
      setActiveId(fallback.id);
      setActivePersonaId(fallback.id);
      onChange?.(fallback);
    }
  };

  return (
    <div className="persona-picker" ref={rootRef}>
      <button
        // Always accent-bordered: the active persona (Default included)
        // must read as a clear, always-on indicator (#504), not an "off"
        // state the way the removed "Aucune" option used to look.
        className="persona-picker__trigger persona-picker__trigger--active"
        onClick={() => {
          // Phone (#117): the menu is wider than the trigger and anchored
          // to its right edge, which pushed it off the left of the screen
          // (left=-54px measured). Pin it to the viewport under the trigger.
          const rect = rootRef.current?.getBoundingClientRect();
          setMenuStyle(rect && window.innerWidth <= 768
            ? { position: 'fixed', left: 12, right: 12, top: rect.bottom + 6, minWidth: 0, maxWidth: 'none', boxSizing: 'border-box' }
            : undefined);
          setOpen(v => !v); setEditing(null);
        }}
        title={t('ai.personaTitle')}
      >
        <User size={12} />
        <span>{active.name}</span>
        <ChevronDown size={11} />
      </button>

      {open && (
        <div className="persona-picker__menu" style={menuStyle}>
          {editing ? (
            <div className="persona-picker__editor">
              <input
                className="persona-picker__editor-name"
                placeholder={t('ai.personaNamePlaceholder')}
                value={draftName}
                onChange={e => setDraftName(e.target.value)}
                maxLength={MAX_PERSONA_NAME_LENGTH}
                autoFocus
              />
              <textarea
                className="persona-picker__editor-instructions"
                placeholder={t('ai.personaInstructionsPlaceholder')}
                value={draftInstructions}
                onChange={e => setDraftInstructions(e.target.value)}
                rows={4}
                maxLength={MAX_PERSONA_INSTRUCTIONS_LENGTH}
              />
              <div className="persona-picker__editor-actions">
                <button onClick={() => setEditing(null)}>{t('ai.personaCancel')}</button>
                <button className="primary" onClick={saveDraft} disabled={!draftName.trim()}>
                  {t('ai.personaSave')}
                </button>
              </div>
            </div>
          ) : (
            <>
              {error && <div className="persona-picker__error" role="alert">{error}</div>}
              {personas.map(p => (
                <div key={p.id} className={`persona-picker__item${p.id === activeId ? ' active' : ''}`}>
                  <div
                    className="persona-picker__item-main"
                    onClick={() => select(p.id)}
                    {...pressable(() => select(p.id))}
                    aria-current={p.id === activeId ? 'true' : undefined}
                  >
                    {p.id === activeId && <Check size={12} />}
                    <span>{p.name}</span>
                    {p.builtin && <span className="persona-picker__builtin-badge">{t('ai.personaBuiltin')}</span>}
                  </div>
                  {!p.builtin && (
                    <>
                      <button className="persona-picker__item-action" onClick={() => startEdit(p)} title={t('ai.personaEdit')}>
                        <Pencil size={11} />
                      </button>
                      <button className="persona-picker__item-action persona-picker__item-action--danger" onClick={() => removePersona(p.id)} title={t('ai.personaDelete')}>
                        <Trash2 size={11} />
                      </button>
                    </>
                  )}
                </div>
              ))}
              <button
                className="persona-picker__add"
                onClick={startCreate}
                disabled={atCap}
                title={atCap ? t('ai.personaCapReached', { max: MAX_CUSTOM_PERSONAS }) : undefined}
              >
                <Plus size={12} /> {t('ai.personaAdd')}
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}
