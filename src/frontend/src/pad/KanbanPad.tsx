import React, { useState, useCallback, useRef, useEffect } from 'react';
import {
  Plus, X, GripVertical, Trash2, Bookmark, ChevronDown,
  Paperclip, Calendar,
} from 'lucide-react';
import { FieldValueRow, AttachmentList } from './FieldEditor';
import type { FieldDef, FieldValue, FieldType, Attachment, Priority } from './fieldTypes';
import { uid, PRIORITY_LABELS, PRIORITY_COLORS, FIELD_TYPE_LABELS } from './fieldTypes';
import { snapshotDomPad } from '../lib/thumbnailSnapshot';
import { enqueueSerializedSave } from '../lib/saveQueue';
import { retryStructuredSaveAfterMetadataChange } from '../lib/metadataConflict';
import { useRetryOnReconnect } from '../hooks/useRetryOnReconnect';
import { advanceStructuredPadDraftVersion, clearStructuredPadDraft, fetchAndSnapshotStructuredPadVersion, hasStructuredPadDraft, isStructuredPadDraftStale, readStructuredPadDraftRecord, removeStructuredPadDraft, UNKNOWN_STRUCTURED_DRAFT_BASELINE, writeStructuredPadDraft } from '../lib/structuredPadDraft';
import { Badge, Button, EmptyState, IconButton, Input } from '../ui/primitives';
import './KanbanPad.scss';
import { apiFetch } from '../api/client';

/* ─── Data types ─── */

export interface KanbanCard {
  id: string;
  title: string;
  desc?: string;
  color?: string;
  priority?: Priority;
  dueDate?: string;
  labels?: string[];
  fields?: FieldValue[];
  attachments?: Attachment[];
}

export interface KanbanColumn {
  id: string;
  title: string;
  color?: string;
  cards: KanbanCard[];
}

export interface KanbanCardTemplate {
  id: string;
  name: string;
  card: Omit<KanbanCard, 'id'>;
}

export interface KanbanData {
  columns: KanbanColumn[];
  fieldSchema?: FieldDef[];
  cardTemplates?: KanbanCardTemplate[];
  // Optimistic-concurrency baseline echoed by the API. Never sent inside the
  // pad body on save — used as the top-level `expected_updated_at`.
  updated_at?: string;
}

interface Props {
  padId: string;
  data: KanbanData;
  onDataChange: (data: KanbanData) => void;
}

/* ─── Constants ─── */

const CARD_COLORS = ['', '#f38ba8', '#fab387', '#f9e2af', '#a6e3a1', '#89dceb', '#89b4fa', '#cba6f7'];
const CARD_COLOR_LABELS = ['Aucune', 'Rose', 'Orange', 'Jaune', 'Vert', 'Cyan', 'Bleu', 'Violet'];
const SAVE_DEBOUNCE = 600;
const PRIORITIES: Priority[] = ['none', 'low', 'medium', 'high', 'urgent'];

/* ─── Helpers ─── */

function formatDate(d: string) {
  if (!d) return '';
  const dt = new Date(d + 'T00:00:00');
  return dt.toLocaleDateString('fr-FR', { day: '2-digit', month: 'short' });
}

function isOverdue(d: string) {
  return d && new Date(d + 'T00:00:00') < new Date();
}

/* ─── Card modal ─── */

interface CardModalProps {
  card: KanbanCard;
  columns: KanbanColumn[];
  currentColumnId: string;
  schema: FieldDef[];
  templates: KanbanCardTemplate[];
  onSave: (card: KanbanCard) => void;
  onMoveColumn: (card: KanbanCard, columnId: string) => void;
  onDelete: () => void;
  onSaveAsTemplate: (name: string, card: KanbanCard) => void;
  onSchemaChange: (schema: FieldDef[]) => void;
  onClose: () => void;
}

function CardModal({ card, columns, currentColumnId, schema, templates, onSave, onMoveColumn, onDelete, onSaveAsTemplate, onSchemaChange, onClose }: CardModalProps) {
  const modalRef = useRef<HTMLDivElement>(null);
  const [draft, setDraft] = useState<KanbanCard>({ ...card });
  const [saveTplName, setSaveTplName] = useState('');
  const [showSaveTpl, setShowSaveTpl] = useState(false);
  // Inline add-field form
  const [addingField, setAddingField] = useState(false);
  const [newFieldName, setNewFieldName] = useState('');
  const [newFieldType, setNewFieldType] = useState<FieldType>('text');
  const [newFieldOptions, setNewFieldOptions] = useState('');

  // A patch value of `undefined` clears the field (exactOptionalPropertyTypes:
  // Partial<KanbanCard> alone would reject explicit undefined).
  const upd = (patch: { [K in keyof KanbanCard]?: KanbanCard[K] | undefined }) =>
    setDraft(d => {
      const next = { ...d, ...patch } as KanbanCard;
      for (const k of Object.keys(patch) as (keyof KanbanCard)[]) {
        if (patch[k] === undefined) delete (next as Partial<KanbanCard>)[k];
      }
      return next;
    });
  const handleSave = () => { onSave(draft); onClose(); };

  const handleBackdrop = (e: React.MouseEvent<HTMLDivElement>) => {
    if (e.target === e.currentTarget) handleSave();
  };

  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        handleSave();
        return;
      }
      if (e.key !== 'Tab') return;

      const focusable = modalRef.current?.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      if (!focusable?.length) {
        e.preventDefault();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (e.shiftKey && (active === first || !modalRef.current?.contains(active))) {
        e.preventDefault();
        last?.focus();
      } else if (!e.shiftKey && (active === last || !modalRef.current?.contains(active))) {
        e.preventDefault();
        first?.focus();
      }
    };
    window.addEventListener('keydown', h);
    return () => window.removeEventListener('keydown', h);
  }, [draft]);

  const commitNewField = () => {
    if (!newFieldName.trim()) return;
    const field: FieldDef = {
      id: uid(), name: newFieldName.trim(), type: newFieldType,
      ...(newFieldType === 'select'
        ? { options: newFieldOptions.split(',').map(s => s.trim()).filter(Boolean) }
        : {}),
    };
    onSchemaChange([...schema, field]);
    setNewFieldName(''); setNewFieldType('text'); setNewFieldOptions(''); setAddingField(false);
  };

  const overdue = draft.dueDate && isOverdue(draft.dueDate);

  return (
    <div className="card-modal__backdrop" onClick={handleBackdrop}>
      <div
        className="card-modal"
        ref={modalRef}
        role="dialog"
        aria-modal="true"
        aria-label={draft.title.trim() ? `Modifier la carte ${draft.title}` : 'Nouvelle carte'}
        onClick={e => e.stopPropagation()}
      >
        {/* Header: priority + close */}
        <div className="card-modal__header">
          <select
            className="card-modal__priority-sel"
            aria-label="Priorité de la carte"
            value={draft.priority ?? 'none'}
            onChange={e => upd({ priority: e.target.value as Priority })}
            style={{ borderLeftColor: PRIORITY_COLORS[draft.priority ?? 'none'] }}
          >
            {PRIORITIES.map(p => <option key={p} value={p}>{PRIORITY_LABELS[p]}</option>)}
          </select>
          <IconButton className="card-modal__close" label="Enregistrer et fermer la carte" size="sm" onClick={handleSave}><X size={15} /></IconButton>
        </div>

        {/* Title */}
        <textarea
          className="card-modal__title"
          aria-label="Titre de la carte"
          value={draft.title}
          onChange={e => upd({ title: e.target.value })}
          placeholder="Titre de la carte"
          rows={2}
          autoFocus
        />

        <div className="card-modal__prop-row">
          <label className="card-modal__prop-label" htmlFor="kanban-card-column">Colonne</label>
          <select
            id="kanban-card-column"
            className="card-modal__column-select"
            value={currentColumnId}
            onChange={e => onMoveColumn(draft, e.target.value)}
          >
            {columns.map(column => <option key={column.id} value={column.id}>{column.title}</option>)}
          </select>
        </div>

        {/* Color strip */}
        <div className="card-modal__colors">
          {CARD_COLORS.map((c, index) => (
            <button
              key={c || 'none'}
              className={`card-modal__color-dot${draft.color === c ? ' card-modal__color-dot--active' : ''}`}
              type="button"
              aria-label={`Couleur ${CARD_COLOR_LABELS[index]}`}
              aria-pressed={draft.color === c || (!draft.color && !c)}
              style={{ background: c || 'var(--ap-bg3)' }}
              onClick={() => upd({ color: c || undefined })}
            />
          ))}
        </div>

        {/* Description */}
        <div className="card-modal__section">
          <div className="card-modal__section-label">Description</div>
          <textarea
            className="card-modal__desc"
            aria-label="Description de la carte"
            value={draft.desc ?? ''}
            onChange={e => upd({ desc: e.target.value })}
            placeholder="Ajouter une description…"
            rows={3}
          />
        </div>

        {/* Due date */}
        <div className="card-modal__prop-row">
          <span className="card-modal__prop-label"><Calendar size={11} /> Échéance</span>
          <div className="card-modal__due-row">
            <input
              type="date"
              aria-label="Échéance de la carte"
              className={`card-modal__date-input${overdue ? ' card-modal__date-input--overdue' : ''}`}
              value={draft.dueDate ?? ''}
              onChange={e => upd({ dueDate: e.target.value || undefined })}
            />
            {draft.dueDate && (
              <IconButton className="card-modal__date-clear" label="Effacer l’échéance" size="sm" onClick={() => upd({ dueDate: undefined })}><X size={10} /></IconButton>
            )}
          </div>
        </div>

        {/* ── Propriétés (champs custom + bouton ajouter) ── */}
        <div className="card-modal__section">
          <div className="card-modal__section-label">Propriétés</div>

          {/* Existing fields */}
          {schema.map(field => (
            <FieldValueRow
              key={field.id}
              field={field}
              values={draft.fields ?? []}
              onChange={fields => upd({ fields })}
            />
          ))}

          {/* Inline add field form */}
          {addingField ? (
            <div className="card-modal__add-field-form">
              <Input
                autoFocus
                aria-label="Nom de la propriété"
                placeholder="Nom de la propriété"
                value={newFieldName}
                onChange={e => setNewFieldName(e.target.value)}
                onKeyDown={e => { if (e.key === 'Enter') commitNewField(); if (e.key === 'Escape') setAddingField(false); }}
              />
              <select aria-label="Type de propriété" value={newFieldType} onChange={e => setNewFieldType(e.target.value as FieldType)} className="card-modal__field-type">
                {(Object.keys(FIELD_TYPE_LABELS) as FieldType[]).map(t => (
                  <option key={t} value={t}>{FIELD_TYPE_LABELS[t]}</option>
                ))}
              </select>
              {newFieldType === 'select' && (
                <Input
                  placeholder="Options séparées par virgule"
                  aria-label="Options de la propriété"
                  value={newFieldOptions}
                  onChange={e => setNewFieldOptions(e.target.value)}
                />
              )}
              <div style={{ display: 'flex', gap: 'var(--ap-space-2)' }}>
                <Button size="sm" onClick={commitNewField}>Ajouter</Button>
                <Button variant="ghost" size="sm" onClick={() => setAddingField(false)}>Annuler</Button>
              </div>
            </div>
          ) : (
            <Button variant="ghost" size="sm" className="card-modal__add-prop-btn" onClick={() => setAddingField(true)}>
              <Plus size={12} /> Ajouter une propriété
            </Button>
          )}
        </div>

        {/* Attachments */}
        <div className="card-modal__section">
          <div className="card-modal__section-label"><Paperclip size={12} /> Pièces jointes</div>
          <AttachmentList
            attachments={draft.attachments ?? []}
            onChange={attachments => upd({ attachments })}
          />
        </div>

        {/* Footer */}
        <div className="card-modal__footer">
          <div className="card-modal__footer-left">
            {showSaveTpl ? (
              <div className="card-modal__save-tpl">
                <Input
                  autoFocus aria-label="Nom du modèle" placeholder="Nom du modèle" value={saveTplName}
                  onChange={e => setSaveTplName(e.target.value)}
                  onKeyDown={e => {
                    if (e.key === 'Enter' && saveTplName.trim()) { onSaveAsTemplate(saveTplName.trim(), draft); setSaveTplName(''); setShowSaveTpl(false); }
                    if (e.key === 'Escape') setShowSaveTpl(false);
                  }}
                />
                <Button size="sm"
                  onClick={() => { if (saveTplName.trim()) { onSaveAsTemplate(saveTplName.trim(), draft); setSaveTplName(''); setShowSaveTpl(false); } }}>
                  Enregistrer
                </Button>
              </div>
            ) : (
              <Button variant="ghost" size="sm" onClick={() => setShowSaveTpl(true)}>
                <Bookmark size={12} /> Enregistrer comme modèle
              </Button>
            )}
          </div>
          <Button variant="danger" size="sm" onClick={() => { onDelete(); onClose(); }}>
            <Trash2 size={12} /> Supprimer
          </Button>
        </div>
      </div>
    </div>
  );
}

/* ─── Card component (compact view) ─── */

function Card({
  card, colId, onEdit, onDelete, onDragStart, onDragEnd, schema,
}: {
  card: KanbanCard;
  colId: string;
  onEdit: () => void;
  onDelete: () => void;
  onDragStart: (cardId: string, fromColId: string) => void;
  onDragEnd: () => void;
  schema: FieldDef[];
}) {
  const priority = card.priority ?? 'none';
  const priorityColor = PRIORITY_COLORS[priority];
  const overdue = card.dueDate && isOverdue(card.dueDate);

  return (
    <div
      className="kanban__card"
      role="group"
      aria-label={`Carte : ${card.title || 'Sans titre'}`}
      style={{
        borderLeftColor: card.color || (priority !== 'none' ? priorityColor : 'transparent'),
      }}
      draggable
      onDragStart={e => { e.stopPropagation(); onDragStart(card.id, colId); }}
      onDragEnd={onDragEnd}
    >
      <div className="kanban__card-top">
        <GripVertical size={12} className="kanban__card-grip" onClick={e => e.stopPropagation()} />
        <button
          type="button"
          className="kanban__card-title kanban__card-title-button"
          aria-label={`Modifier la carte ${card.title || 'Sans titre'}`}
          onClick={onEdit}
        >{card.title || 'Sans titre'}</button>
        <IconButton
          className="kanban__card-del"
          size="sm"
          label={`Supprimer la carte ${card.title || 'Sans titre'}`}
          onClick={e => { e.stopPropagation(); onDelete(); }}
          title="Supprimer"
        >
          <X size={11} />
        </IconButton>
      </div>

      {/* Meta row: due date, attachment count, desc indicator */}
      {(card.dueDate || (card.attachments?.length ?? 0) > 0 || card.desc) && (
        <div className="kanban__card-meta">
          {card.dueDate && (
            <span className={`kanban__card-due${overdue ? ' kanban__card-due--overdue' : ''}`}>
              <Calendar size={10} /> {formatDate(card.dueDate)}
            </span>
          )}
          {(card.attachments?.length ?? 0) > 0 && (
            <span className="kanban__card-att"><Paperclip size={10} /> {card.attachments!.length}</span>
          )}
        </div>
      )}

      {/* Custom field previews (first 2 with values) */}
      {schema.filter(f => {
        const v = card.fields?.find(fv => fv.fieldId === f.id)?.value;
        return v !== null && v !== undefined && v !== '';
      }).slice(0, 2).map(f => {
        const v = card.fields?.find(fv => fv.fieldId === f.id)?.value;
        return (
          <div key={f.id} className="kanban__card-field">
            <span className="kanban__card-field-name">{f.name}</span>
            <span className="kanban__card-field-val">
              {f.type === 'checkbox' ? (v ? '✓' : '✗') : String(v)}
            </span>
          </div>
        );
      })}
    </div>
  );
}

/* ─── Column component ─── */

function Column({
  col, schema, templates, onUpdate, onDelete, onAddCard, onAddFromTemplate,
  onUpdateCard, onDeleteCard,
  onDragStart, onDragEnd, onDrop,
  dragOver, onDragOver, onDragLeave,
  onOpenCard,
}: {
  col: KanbanColumn;
  schema: FieldDef[];
  templates: KanbanCardTemplate[];
  onUpdate: (c: KanbanColumn) => void;
  onDelete: () => void;
  onAddCard: () => void;
  onAddFromTemplate: (tpl: KanbanCardTemplate) => void;
  onUpdateCard: (card: KanbanCard) => void;
  onDeleteCard: (cardId: string) => void;
  onDragStart: (cardId: string, fromColId: string) => void;
  onDragEnd: () => void;
  onDrop: (toColId: string) => void;
  dragOver: boolean;
  onDragOver: (colId: string) => void;
  onDragLeave: () => void;
  onOpenCard: (card: KanbanCard) => void;
}) {
  const [editTitle, setEditTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState(col.title);
  const [showTplMenu, setShowTplMenu] = useState(false);

  const commitTitle = () => {
    if (titleDraft.trim()) onUpdate({ ...col, title: titleDraft.trim() });
    else setTitleDraft(col.title);
    setEditTitle(false);
  };

  return (
    <div
      className={`kanban__column${dragOver ? ' kanban__column--drag-over' : ''}`}
      onDragOver={e => { e.preventDefault(); onDragOver(col.id); }}
      onDragLeave={onDragLeave}
      onDrop={e => { e.preventDefault(); onDrop(col.id); }}
    >
      <div className="kanban__col-header">
        {editTitle ? (
          <Input
            autoFocus
            aria-label={`Nom de la colonne ${col.title}`}
            className="kanban__col-title kanban__inline-input"
            value={titleDraft}
            onChange={e => setTitleDraft(e.target.value)}
            onBlur={commitTitle}
            onKeyDown={e => { if (e.key === 'Enter') commitTitle(); if (e.key === 'Escape') { setTitleDraft(col.title); setEditTitle(false); } }}
          />
        ) : (
          <span className="kanban__col-title" onDoubleClick={() => setEditTitle(true)}>{col.title}</span>
        )}
        <Badge className="kanban__col-count">{col.cards.length}</Badge>
        <IconButton className="kanban__col-del" size="sm" label={`Supprimer la colonne ${col.title}`} onClick={onDelete} title="Supprimer">
          <Trash2 size={12} />
        </IconButton>
      </div>

      <div className="kanban__cards">
        {col.cards.length === 0 && <EmptyState title="Aucune carte" />}
        {col.cards.map(card => (
          <Card
            key={card.id}
            card={card}
            colId={col.id}
            schema={schema}
            onEdit={() => onOpenCard(card)}
            onDelete={() => onDeleteCard(card.id)}
            onDragStart={onDragStart}
            onDragEnd={onDragEnd}
          />
        ))}
      </div>

      <div className="kanban__add-row">
        <Button variant="ghost" size="sm" className="kanban__add-card" onClick={onAddCard}>
          <Plus size={13} /> Ajouter
        </Button>
        {templates.length > 0 && (
          <div className="kanban__tpl-wrap">
            <Button
              variant="ghost"
              size="sm"
              className="kanban__tpl-btn"
              type="button"
              aria-label={`Modèles pour la colonne ${col.title}`}
              aria-expanded={showTplMenu}
              onClick={() => setShowTplMenu(v => !v)}
              title="Depuis un modèle"
            >
              <Bookmark size={12} /> <ChevronDown size={10} />
            </Button>
            {showTplMenu && (
              <div className="kanban__tpl-menu">
                {templates.map(tpl => (
                  <Button
                    key={tpl.id}
                    variant="ghost"
                    size="sm"
                    className="kanban__tpl-item"
                    onClick={() => { onAddFromTemplate(tpl); setShowTplMenu(false); }}
                  >
                    {tpl.name}
                  </Button>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

/* ─── Main KanbanPad ─── */

export default function KanbanPad({ padId, data, onDataChange }: Props) {
  const padIdRef = useRef(padId);
  padIdRef.current = padId;
  const [initialDraft] = useState(() => readStructuredPadDraftRecord<KanbanData>(padId));
  const initialData = initialDraft?.data ?? data;
  const [columns, setColumns] = useState<KanbanColumn[]>(initialData.columns ?? []);
  const [schema, setSchema] = useState<FieldDef[]>(initialData.fieldSchema ?? []);
  const [templates, setTemplates] = useState<KanbanCardTemplate[]>(initialData.cardTemplates ?? []);
  const [openCard, setOpenCard] = useState<KanbanCard | null>(null);
  const [openCardColId, setOpenCardColId] = useState<string | null>(null);
  const [dragCard, setDragCard] = useState<{ cardId: string; fromColId: string } | null>(null);
  const [dragOverColId, setDragOverColId] = useState<string | null>(null);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const saveQueue = useRef<Promise<void>>(Promise.resolve());
  const baselineUnknown = Boolean(initialDraft && (!initialDraft.baselineKnown || !initialDraft.expectedUpdatedAt));
  const initialConflict = Boolean(initialDraft && isStructuredPadDraftStale(initialDraft, data.updated_at ?? null));
  const baselineUnknownRef = useRef(baselineUnknown);
  const lastUpdatedAt = useRef<string | null>(initialDraft ? (initialDraft.baselineKnown ? initialDraft.expectedUpdatedAt : UNKNOWN_STRUCTURED_DRAFT_BASELINE) : (data.updated_at ?? null));
  const persistedData = useRef<KanbanData>(data);
  const allowMetadataRetry = useRef(!initialDraft);
  const [conflict, setConflict] = useState(initialConflict);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [draftRestored, setDraftRestored] = useState(() => hasStructuredPadDraft(padId));
  const [draftBaselineUnknown, setDraftBaselineUnknown] = useState(baselineUnknown);
  const [draftAvailable, setDraftAvailable] = useState(true);
  const boardRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (saveTimer.current) clearTimeout(saveTimer.current);
    const draft = readStructuredPadDraftRecord<KanbanData>(padId);
    persistedData.current = data;
    allowMetadataRetry.current = !draft;
    const restored = draft?.data ?? data;
    setColumns(restored.columns ?? []);
    setSchema(restored.fieldSchema ?? []);
    setTemplates(restored.cardTemplates ?? []);
    const isBaselineUnknown = Boolean(draft && (!draft.baselineKnown || !draft.expectedUpdatedAt));
    baselineUnknownRef.current = isBaselineUnknown;
    lastUpdatedAt.current = draft ? (draft.baselineKnown ? draft.expectedUpdatedAt : UNKNOWN_STRUCTURED_DRAFT_BASELINE) : (data.updated_at ?? null);
    setConflict(Boolean(draft && isStructuredPadDraftStale(draft, data.updated_at ?? null)));
    setSaveError(null);
    setDraftRestored(hasStructuredPadDraft(padId));
    setDraftBaselineUnknown(isBaselineUnknown);
  }, [padId]);

  const save = useCallback((cols: KanbanColumn[], sc: FieldDef[], tpls: KanbanCardTemplate[]) => {
    const savePadId = padId;
    if (saveTimer.current) clearTimeout(saveTimer.current);
    const d: KanbanData = { columns: cols, fieldSchema: sc, cardTemplates: tpls };
    setDraftAvailable(writeStructuredPadDraft(padId, d, lastUpdatedAt.current, !baselineUnknownRef.current));
    setSaveError(null);
    saveTimer.current = setTimeout(() => {
      void enqueueSerializedSave(saveQueue, async () => {
      if (padIdRef.current !== savePadId) return;
      const expectedUpdatedAt = lastUpdatedAt.current;
      onDataChange(d);
      try {
        let res = await apiFetch(`/api/pad/${savePadId}/data`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ data: d, expected_updated_at: expectedUpdatedAt }),
        });
        if (res.status === 409 && padIdRef.current === savePadId && allowMetadataRetry.current) {
          res = await retryStructuredSaveAfterMetadataChange(savePadId, persistedData.current, d) ?? res;
        }
        if (res.status === 409) {
          if (padIdRef.current === savePadId) setConflict(true);
          return;
        }
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        if (res.ok) {
          const j = await res.json().catch(() => null);
          if (j?.updated_at) {
            if (padIdRef.current === savePadId) lastUpdatedAt.current = j.updated_at;
            advanceStructuredPadDraftVersion(savePadId, d, j.updated_at);
          }
          clearStructuredPadDraft(savePadId, d);
          if (padIdRef.current !== savePadId) return;
          persistedData.current = d;
          allowMetadataRetry.current = true;
          setConflict(false);
          setSaveError(null);
          setDraftRestored(false);
          baselineUnknownRef.current = false;
          setDraftBaselineUnknown(false);
          // Best-effort Dashboard card thumbnail — throttled internally, so
          // firing on every save is fine.
          if (boardRef.current) void snapshotDomPad(savePadId, boardRef.current);
        }
      } catch (e) {
        if (padIdRef.current === savePadId) setSaveError(e instanceof Error ? e.message : 'Erreur réseau');
      }
      });
    }, SAVE_DEBOUNCE);
  }, [padId, onDataChange]);

  useRetryOnReconnect(Boolean(saveError) && !conflict, () => save(columns, schema, templates));

  const discardDraftAndLoadServer = () => {
    if (saveTimer.current) clearTimeout(saveTimer.current);
    removeStructuredPadDraft(padId);
    window.location.reload();
  };

  const overwriteServerWithDraft = async () => {
    const targetPadId = padId;
    try {
      const updatedAt = await fetchAndSnapshotStructuredPadVersion(targetPadId);
      if (padIdRef.current !== targetPadId) return;
      lastUpdatedAt.current = updatedAt;
      baselineUnknownRef.current = false;
      setDraftBaselineUnknown(false);
      setConflict(false);
      save(columns, schema, templates);
    } catch (error) {
      if (padIdRef.current === targetPadId) setSaveError(error instanceof Error ? error.message : 'Impossible de vérifier la version serveur');
    }
  };

  const update = (cols: KanbanColumn[], sc = schema, tpls = templates) => {
    setColumns(cols); save(cols, sc, tpls);
  };

  const updateSchema = (sc: FieldDef[]) => { setSchema(sc); save(columns, sc, templates); };
  const updateTemplates = (tpls: KanbanCardTemplate[]) => { setTemplates(tpls); save(columns, schema, tpls); };

  const addColumn = () => {
    const col: KanbanColumn = { id: uid(), title: 'Nouvelle colonne', cards: [] };
    update([...columns, col]);
  };

  const updateColumn = (col: KanbanColumn) => update(columns.map(c => c.id === col.id ? col : c));
  const deleteColumn = (colId: string) => update(columns.filter(c => c.id !== colId));

  const addCard = (colId: string) => {
    const card: KanbanCard = { id: uid(), title: 'Nouvelle carte', priority: 'none', fields: [], attachments: [] };
    update(columns.map(c => c.id === colId ? { ...c, cards: [...c.cards, card] } : c));
    setOpenCard(card);
    setOpenCardColId(colId);
  };

  const addFromTemplate = (colId: string, tpl: KanbanCardTemplate) => {
    const card: KanbanCard = { ...tpl.card, id: uid() };
    update(columns.map(c => c.id === colId ? { ...c, cards: [...c.cards, card] } : c));
  };

  const updateCard = (colId: string, updated: KanbanCard) => {
    const next = columns.map(c =>
      c.id === colId ? { ...c, cards: c.cards.map(k => k.id === updated.id ? updated : k) } : c
    );
    setOpenCard(updated);
    update(next);
  };

  const moveCardToColumn = (fromColId: string, card: KanbanCard, toColId: string) => {
    if (fromColId === toColId) return;
    const next = columns.map(col => {
      if (col.id === fromColId) return { ...col, cards: col.cards.filter(item => item.id !== card.id) };
      if (col.id === toColId) return { ...col, cards: [...col.cards, card] };
      return col;
    });
    update(next);
    setOpenCard(null);
    setOpenCardColId(null);
  };

  const deleteCard = (colId: string, cardId: string) => {
    update(columns.map(c => c.id === colId ? { ...c, cards: c.cards.filter(k => k.id !== cardId) } : c));
  };

  const handleDrop = (toColId: string) => {
    if (!dragCard) return;
    const { cardId, fromColId } = dragCard;
    if (fromColId === toColId) { setDragCard(null); setDragOverColId(null); return; }
    let moved: KanbanCard | undefined;
    const next = columns
      .map(c => {
        if (c.id === fromColId) { moved = c.cards.find(k => k.id === cardId); return { ...c, cards: c.cards.filter(k => k.id !== cardId) }; }
        return c;
      })
      .map(c => c.id === toColId && moved ? { ...c, cards: [...c.cards, moved!] } : c);
    setDragCard(null); setDragOverColId(null);
    update(next);
  };

  const saveAsTemplate = (name: string, card: KanbanCard) => {
    const { id, ...rest } = card;
    const tpl: KanbanCardTemplate = { id: uid(), name, card: rest };
    updateTemplates([...templates, tpl]);
  };

  return (
    <div className="kanban" ref={boardRef}>
      {conflict && (
        <div role="alert" style={{ background: 'var(--ap-yellow)', color: '#000', padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>
          {draftBaselineUnknown ? '⚠️ Ce brouillon ancien ne contient pas la version serveur de référence.' : '⚠️ Ce tableau a été modifié sur un autre appareil.'}
          {' '}<Button variant="danger" size="sm" onClick={overwriteServerWithDraft}>Écraser la version serveur avec ce brouillon</Button>
          <Button variant="ghost" size="sm" onClick={discardDraftAndLoadServer}>Abandonner le brouillon et charger la version serveur</Button>
        </div>
      )}
      {draftRestored && !conflict && <div role="status" style={{ padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>Brouillon local récupéré. <Button size="sm" onClick={() => save(columns, schema, templates)}>Enregistrer maintenant</Button></div>}
      {saveError && <div role="alert" style={{ padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>⚠️ Échec de sauvegarde ({saveError}). {draftAvailable ? 'Brouillon conservé sur cet appareil.' : 'Échec de la copie locale : garde cette page ouverte et réessaie.'} <Button size="sm" onClick={() => save(columns, schema, templates)}>Réessayer</Button></div>}
      <div className="kanban__main">
        {/* Board */}
        <div className="kanban__board">
          {columns.map(col => (
            <Column
              key={col.id}
              col={col}
              schema={schema}
              templates={templates}
              onUpdate={updateColumn}
              onDelete={() => deleteColumn(col.id)}
              onAddCard={() => addCard(col.id)}
              onAddFromTemplate={tpl => addFromTemplate(col.id, tpl)}
              onUpdateCard={card => updateCard(col.id, card)}
              onDeleteCard={cardId => deleteCard(col.id, cardId)}
              onDragStart={(cardId, fromColId) => setDragCard({ cardId, fromColId })}
              onDragEnd={() => { setDragCard(null); setDragOverColId(null); }}
              onDrop={handleDrop}
              dragOver={dragOverColId === col.id}
              onDragOver={setDragOverColId}
              onDragLeave={() => setDragOverColId(null)}
              onOpenCard={card => { setOpenCard(card); setOpenCardColId(col.id); }}
            />
          ))}

          <Button variant="ghost" className="kanban__add-col" onClick={addColumn}>
            <Plus size={16} /> Ajouter une colonne
          </Button>
        </div>
      </div>

      {/* Card modal */}
      {openCard && openCardColId && (
        <CardModal
          card={openCard}
          columns={columns}
          currentColumnId={openCardColId}
          schema={schema}
          templates={templates}
          onSave={updated => updateCard(openCardColId, updated)}
          onMoveColumn={(updated, toColId) => moveCardToColumn(openCardColId, updated, toColId)}
          onDelete={() => { deleteCard(openCardColId, openCard.id); setOpenCard(null); setOpenCardColId(null); }}
          onSaveAsTemplate={saveAsTemplate}
          onSchemaChange={updateSchema}
          onClose={() => { setOpenCard(null); setOpenCardColId(null); }}
        />
      )}
    </div>
  );
}
