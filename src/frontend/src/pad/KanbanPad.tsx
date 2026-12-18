import React, { useState, useCallback, useRef, useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Plus, X, GripVertical, Trash2, Bookmark, ChevronDown, ChevronUp,
  Paperclip, Calendar, ArrowLeftRight,
} from 'lucide-react';
import { FieldValueRow, AttachmentList } from './FieldEditor';
import type { FieldDef, FieldValue, FieldType, Attachment, Priority } from './fieldTypes';
import { uid, PRIORITY_COLORS } from './fieldTypes';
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

// Matte violet/neutral scale from the --ap-* tokens (brand violet
// #534AB7 / #AFA9EC via --ap-accent/--ap-accent2), same scale as the Gantt
// bars. Was a pastel Catppuccin rainbow. Stored as token expressions so
// card strips follow the active theme.
const CARD_COLORS = [
  '',
  'var(--ap-accent)',
  'var(--ap-text2)',
  'var(--ap-accent2)',
  'color-mix(in srgb, var(--ap-accent) 60%, var(--ap-text2))',
  'var(--ap-bg4)',
  'color-mix(in srgb, var(--ap-accent2) 55%, var(--ap-bg4))',
  'color-mix(in srgb, var(--ap-accent) 38%, var(--ap-bg4))',
];

// Cards saved with the old pastel palette render in the new scale instead
// of keeping the rainbow alive; the stored value is left untouched.
const LEGACY_CARD_COLORS: Record<string, string> = {
  '#f38ba8': CARD_COLORS[1]!,
  '#fab387': CARD_COLORS[7]!,
  '#f9e2af': CARD_COLORS[6]!,
  '#a6e3a1': CARD_COLORS[2]!,
  '#89dceb': CARD_COLORS[5]!,
  '#89b4fa': CARD_COLORS[4]!,
  '#cba6f7': CARD_COLORS[3]!,
};

function resolveCardColor(color: string): string {
  return LEGACY_CARD_COLORS[color.toLowerCase()] ?? color;
}
const SAVE_DEBOUNCE = 600;
const PRIORITIES: Priority[] = ['none', 'low', 'medium', 'high', 'urgent'];

/* ─── Helpers ─── */

function formatDate(d: string, locale: string) {
  if (!d) return '';
  const dt = new Date(d + 'T00:00:00');
  return dt.toLocaleDateString(locale, { day: '2-digit', month: 'short' });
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
  // Just-created card: the prefilled "Nouvelle carte" title is selected so
  // typing replaces it instead of prefixing it (launch audit 2026-12-17).
  selectTitleOnOpen?: boolean;
}

function CardModal({ card, columns, currentColumnId, schema, templates, onSave, onMoveColumn, onDelete, onSaveAsTemplate, onSchemaChange, onClose, selectTitleOnOpen = false }: CardModalProps) {
  const { t } = useTranslation();
  // Local mapping of the shared labels from fieldTypes.ts (not modified here).
  const priorityLabels: Record<Priority, string> = {
    none: t('kanban.priorityNone'), low: t('kanban.priorityLow'), medium: t('kanban.priorityMedium'),
    high: t('kanban.priorityHigh'), urgent: t('kanban.priorityUrgent'),
  };
  const fieldTypeLabels: Record<FieldType, string> = {
    text: t('kanban.fieldTypeText'), number: t('kanban.fieldTypeNumber'), date: t('kanban.fieldTypeDate'),
    select: t('kanban.fieldTypeSelect'), checkbox: t('kanban.fieldTypeCheckbox'), url: t('kanban.fieldTypeUrl'),
  };
  const cardColorLabels = [
    t('kanban.colorNone'), t('kanban.colorViolet'), t('kanban.colorGrey'), t('kanban.colorLightViolet'),
    t('kanban.colorMutedViolet'), t('kanban.colorDarkGrey'), t('kanban.colorPaleViolet'), t('kanban.colorSlate'),
  ];
  const modalRef = useRef<HTMLDivElement>(null);
  // Return focus to the card button that opened the dialog (issue #33
  // keyboard journey): without this, closing dropped focus to <body> and
  // the next Tab restarted from the top of the page. If the card was
  // deleted or moved out of the DOM, the element is gone and we skip.
  // Captured during the first render, before the title-focus effect
  // steals focus; an effect would already see the textarea.
  const [opener] = useState(() => document.activeElement);
  useEffect(() => () => {
    // A column move re-creates the card button in the new column, so the
    // captured opener may be disconnected; fall back to the card's current
    // button. If the card was deleted, neither exists and focus stays put.
    const target = (opener instanceof HTMLElement && document.contains(opener))
      ? opener
      : document.querySelector<HTMLElement>(`[data-kanban-card-button="${CSS.escape(card.id)}"]`);
    target?.focus();
  }, [opener, card.id]);
  const [draft, setDraft] = useState<KanbanCard>({ ...card });
  const titleRef = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const title = titleRef.current;
    if (!title) return;
    title.focus();
    if (selectTitleOnOpen) title.select();
  }, [selectTitleOnOpen]);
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
        // Topmost surface wins (see Dialog): a bubble-phase listener
        // ran after the dashboard's Escape handler, closing both.
        e.preventDefault();
        e.stopPropagation();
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
    window.addEventListener('keydown', h, true);
    return () => window.removeEventListener('keydown', h, true);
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
        aria-label={draft.title.trim() ? t('kanban.editCard', { title: draft.title }) : t('kanban.newCard')}
        onClick={e => e.stopPropagation()}
      >
        {/* Header: priority + close */}
        <div className="card-modal__header">
          <select
            className="card-modal__priority-sel"
            aria-label={t('kanban.cardPriority')}
            value={draft.priority ?? 'none'}
            onChange={e => upd({ priority: e.target.value as Priority })}
            style={{ borderLeftColor: PRIORITY_COLORS[draft.priority ?? 'none'] }}
          >
            {PRIORITIES.map(p => <option key={p} value={p}>{priorityLabels[p]}</option>)}
          </select>
          <IconButton className="card-modal__close" label={t('kanban.saveAndCloseCard')} size="sm" onClick={handleSave}><X size={15} /></IconButton>
        </div>

        {/* Title */}
        <textarea
          ref={titleRef}
          className="card-modal__title"
          aria-label={t('kanban.cardTitle')}
          value={draft.title}
          onChange={e => upd({ title: e.target.value })}
          onKeyDown={e => {
            // Enter validates and closes (Shift+Enter keeps the newline
            // for multi-line titles). Without this, Enter after typing a
            // new card's title just added a line and the save/conflict
            // flow surprised the user on close.
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              handleSave();
            }
          }}
          placeholder={t('kanban.cardTitle')}
          rows={2}
        />

        <div className="card-modal__prop-row">
          <label className="card-modal__prop-label" htmlFor="kanban-card-column">{t('kanban.column')}</label>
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
              className={`card-modal__color-dot${(draft.color ? resolveCardColor(draft.color) : '') === c ? ' card-modal__color-dot--active' : ''}`}
              type="button"
              aria-label={t('kanban.colorLabel', { color: cardColorLabels[index] })}
              aria-pressed={(draft.color ? resolveCardColor(draft.color) : '') === c}
              style={{ background: c || 'var(--ap-bg3)' }}
              onClick={() => upd({ color: c || undefined })}
            />
          ))}
        </div>

        {/* Description */}
        <div className="card-modal__section">
          <div className="card-modal__section-label">{t('kanban.description')}</div>
          <textarea
            className="card-modal__desc"
            aria-label={t('kanban.cardDescription')}
            value={draft.desc ?? ''}
            onChange={e => upd({ desc: e.target.value })}
            placeholder={t('kanban.addDescriptionPlaceholder')}
            rows={3}
          />
        </div>

        {/* Due date */}
        <div className="card-modal__prop-row">
          <span className="card-modal__prop-label"><Calendar size={11} /> {t('kanban.dueDate')}</span>
          <div className="card-modal__due-row">
            <input
              type="date"
              aria-label={t('kanban.cardDueDate')}
              className={`card-modal__date-input${overdue ? ' card-modal__date-input--overdue' : ''}`}
              value={draft.dueDate ?? ''}
              onChange={e => upd({ dueDate: e.target.value || undefined })}
            />
            {draft.dueDate && (
              <IconButton className="card-modal__date-clear" label={t('kanban.clearDueDate')} size="sm" onClick={() => upd({ dueDate: undefined })}><X size={10} /></IconButton>
            )}
          </div>
        </div>

        {/* ── Propriétés (champs custom + bouton ajouter) ── */}
        <div className="card-modal__section">
          <div className="card-modal__section-label">{t('kanban.properties')}</div>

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
                aria-label={t('kanban.propertyName')}
                placeholder={t('kanban.propertyName')}
                value={newFieldName}
                onChange={e => setNewFieldName(e.target.value)}
                onKeyDown={e => { if (e.key === 'Enter') commitNewField(); if (e.key === 'Escape') setAddingField(false); }}
              />
              <select aria-label={t('kanban.propertyType')} value={newFieldType} onChange={e => setNewFieldType(e.target.value as FieldType)} className="card-modal__field-type">
                {(Object.keys(fieldTypeLabels) as FieldType[]).map(ft => (
                  <option key={ft} value={ft}>{fieldTypeLabels[ft]}</option>
                ))}
              </select>
              {newFieldType === 'select' && (
                <Input
                  placeholder={t('kanban.optionsPlaceholder')}
                  aria-label={t('kanban.propertyOptions')}
                  value={newFieldOptions}
                  onChange={e => setNewFieldOptions(e.target.value)}
                />
              )}
              <div style={{ display: 'flex', gap: 'var(--ap-space-2)' }}>
                <Button size="sm" onClick={commitNewField}>{t('kanban.add')}</Button>
                <Button variant="ghost" size="sm" onClick={() => setAddingField(false)}>{t('kanban.cancel')}</Button>
              </div>
            </div>
          ) : (
            <Button variant="ghost" size="sm" className="card-modal__add-prop-btn" onClick={() => setAddingField(true)}>
              <Plus size={12} /> {t('kanban.addProperty')}
            </Button>
          )}
        </div>

        {/* Attachments */}
        <div className="card-modal__section">
          <div className="card-modal__section-label"><Paperclip size={12} /> {t('kanban.attachments')}</div>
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
                  autoFocus aria-label={t('kanban.templateName')} placeholder={t('kanban.templateName')} value={saveTplName}
                  onChange={e => setSaveTplName(e.target.value)}
                  onKeyDown={e => {
                    if (e.key === 'Enter' && saveTplName.trim()) { onSaveAsTemplate(saveTplName.trim(), draft); setSaveTplName(''); setShowSaveTpl(false); }
                    if (e.key === 'Escape') setShowSaveTpl(false);
                  }}
                />
                <Button size="sm"
                  onClick={() => { if (saveTplName.trim()) { onSaveAsTemplate(saveTplName.trim(), draft); setSaveTplName(''); setShowSaveTpl(false); } }}>
                  {t('kanban.save')}
                </Button>
              </div>
            ) : (
              <Button variant="ghost" size="sm" onClick={() => setShowSaveTpl(true)}>
                <Bookmark size={12} /> {t('kanban.saveAsTemplate')}
              </Button>
            )}
          </div>
          <Button variant="danger" size="sm" onClick={() => { onDelete(); onClose(); }}>
            <Trash2 size={12} /> {t('kanban.delete')}
          </Button>
        </div>
      </div>
    </div>
  );
}

/* ─── Card component (compact view) ─── */

function Card({
  card, colId, columns, index, count, onEdit, onDelete, onMoveToColumn, onReorder, onDragStart, onDragEnd, schema,
}: {
  card: KanbanCard;
  colId: string;
  columns: { id: string; title: string }[];
  index: number;
  count: number;
  onEdit: () => void;
  onDelete: () => void;
  onMoveToColumn: (card: KanbanCard, toColId: string) => void;
  onReorder: (card: KanbanCard, direction: -1 | 1) => void;
  onDragStart: (cardId: string, fromColId: string) => void;
  onDragEnd: () => void;
  schema: FieldDef[];
}) {
  const { t, i18n } = useTranslation();
  // Touch move (issue #117): HTML5 drag-and-drop never fires from a finger,
  // so coarse pointers get an explicit "move to…" menu on the card itself
  // (the card dialog's column picker stays the keyboard path). The panel
  // expands inline instead of floating, so the column's scroll area can
  // never clip it on a phone.
  const [moveOpen, setMoveOpen] = useState(false);
  const moveButtonRef = useRef<HTMLButtonElement>(null);
  const moveTargets = columns.filter(c => c.id !== colId);
  // Reorder within the column (issue #117): the menu stays open so
  // repeated taps walk the card up/down; the card keeps its React key,
  // so focus stays on the tapped button — except at the bounds, where
  // the button becomes disabled and focus would drop to <body>: hand
  // it back to the "move" button then.
  const chooseReorder = (direction: -1 | 1) => {
    onReorder(card, direction);
    requestAnimationFrame(() => {
      const active = document.activeElement as HTMLButtonElement | null;
      if (!active || active === document.body || active.disabled) moveButtonRef.current?.focus();
    });
  };
  const chooseMoveTarget = (toColId: string) => {
    setMoveOpen(false);
    onMoveToColumn(card, toColId);
    // The card is re-created in the target column; keep focus on it
    // instead of dropping to <body> (same journey as the dialog move).
    requestAnimationFrame(() => {
      document.querySelector<HTMLElement>(`[data-kanban-card-button="${CSS.escape(card.id)}"]`)?.focus();
    });
  };
  const priority = card.priority ?? 'none';
  const priorityColor = PRIORITY_COLORS[priority];
  const priorityLabel = priority === 'none' ? null : t(`kanban.priority${priority.charAt(0).toUpperCase()}${priority.slice(1)}`);
  const descPreview = card.desc?.replace(/\s+/g, ' ').trim() || null;
  const labels = (card.labels ?? []).map(l => l.trim()).filter(Boolean);
  const overdue = card.dueDate && isOverdue(card.dueDate);

  return (
    <div
      className="kanban__card"
      role="group"
      aria-label={t('kanban.cardLabel', { title: card.title || t('kanban.untitled') })}
      style={{
        borderLeftColor: card.color ? resolveCardColor(card.color) : (priority !== 'none' ? priorityColor : 'color-mix(in srgb, var(--ap-accent) 55%, transparent)'),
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
          data-kanban-card-button={card.id}
          aria-label={t('kanban.editCard', { title: card.title || t('kanban.untitled') })}
          onClick={onEdit}
        >{card.title || t('kanban.untitled')}</button>
        <IconButton
          className="kanban__card-del"
          size="sm"
          label={t('kanban.deleteCard', { title: card.title || t('kanban.untitled') })}
          onClick={e => { e.stopPropagation(); onDelete(); }}
          title={t('kanban.delete')}
        >
          <X size={11} />
        </IconButton>
      </div>

      {/* Real-content preview: the description written in the card dialog
          is readable on the board (2 lines), not hidden behind a click. */}
      {descPreview && <p className="kanban__card-desc">{descPreview}</p>}

      {/* Meta row: priority as text (never colour alone), labels, due
          date, attachment count. */}
      {(priorityLabel || labels.length > 0 || card.dueDate || (card.attachments?.length ?? 0) > 0) && (
        <div className="kanban__card-meta">
          {priorityLabel && (
            <span
              className="kanban__card-priority"
              style={{ '--kanban-priority-color': priorityColor } as React.CSSProperties}
            >
              <span className="kanban__card-priority-dot" aria-hidden />
              {priorityLabel}
            </span>
          )}
          {labels.map(label => (
            <span key={label} className="kanban__card-label">{label}</span>
          ))}
          {card.dueDate && (
            <span className={`kanban__card-due${overdue ? ' kanban__card-due--overdue' : ''}`}>
              <Calendar size={10} /> {formatDate(card.dueDate, i18n.language)}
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

      {(moveTargets.length > 0 || count > 1) && (
        <div className="kanban__card-move">
          <button
            type="button"
            ref={moveButtonRef}
            className="kanban__card-move-btn"
            aria-label={t('kanban.moveCard', { title: card.title || t('kanban.untitled') })}
            aria-expanded={moveOpen}
            onClick={e => { e.stopPropagation(); setMoveOpen(v => !v); }}
            onKeyDown={e => { if (e.key === 'Escape' && moveOpen) { e.stopPropagation(); setMoveOpen(false); } }}
          >
            <ArrowLeftRight size={14} aria-hidden /> {t('kanban.move')}
          </button>
          {moveOpen && (
            <div
              className="kanban__card-move-menu"
              role="group"
              aria-label={t('kanban.moveCard', { title: card.title || t('kanban.untitled') })}
              onKeyDown={e => {
                if (e.key === 'Escape') { e.stopPropagation(); setMoveOpen(false); moveButtonRef.current?.focus(); }
              }}
            >
              {count > 1 && (
                <>
                  <button
                    type="button"
                    className="kanban__card-move-item kanban__card-move-item--reorder"
                    disabled={index === 0}
                    onClick={e => { e.stopPropagation(); chooseReorder(-1); }}
                  >
                    <ChevronUp size={14} aria-hidden /> {t('kanban.moveUp')}
                  </button>
                  <button
                    type="button"
                    className="kanban__card-move-item kanban__card-move-item--reorder"
                    disabled={index === count - 1}
                    onClick={e => { e.stopPropagation(); chooseReorder(1); }}
                  >
                    <ChevronDown size={14} aria-hidden /> {t('kanban.moveDown')}
                  </button>
                </>
              )}
              {moveTargets.map(target => (
                <button
                  key={target.id}
                  type="button"
                  className="kanban__card-move-item"
                  aria-label={t('kanban.moveToColumn', { column: target.title })}
                  onClick={e => { e.stopPropagation(); chooseMoveTarget(target.id); }}
                >
                  {target.title}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/* ─── Column component ─── */

function Column({
  col, columns, schema, templates, onUpdate, onDelete, onAddCard, onAddFromTemplate,
  onUpdateCard, onDeleteCard, onMoveCard, onReorderCard,
  onDragStart, onDragEnd, onDrop,
  dragOver, onDragOver, onDragLeave,
  onOpenCard,
}: {
  col: KanbanColumn;
  columns: { id: string; title: string }[];
  schema: FieldDef[];
  templates: KanbanCardTemplate[];
  onUpdate: (c: KanbanColumn) => void;
  onDelete: () => void;
  onAddCard: () => void;
  onAddFromTemplate: (tpl: KanbanCardTemplate) => void;
  onUpdateCard: (card: KanbanCard) => void;
  onDeleteCard: (cardId: string) => void;
  onMoveCard: (card: KanbanCard, toColId: string) => void;
  onReorderCard: (card: KanbanCard, direction: -1 | 1) => void;
  onDragStart: (cardId: string, fromColId: string) => void;
  onDragEnd: () => void;
  onDrop: (toColId: string) => void;
  dragOver: boolean;
  onDragOver: (colId: string) => void;
  onDragLeave: () => void;
  onOpenCard: (card: KanbanCard) => void;
}) {
  const { t } = useTranslation();
  const [editTitle, setEditTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState(col.title);
  const [showTplMenu, setShowTplMenu] = useState(false);

  const commitTitle = () => {
    if (titleDraft.trim()) onUpdate({ ...col, title: titleDraft.trim() });
    else setTitleDraft(col.title);
    setEditTitle(false);
  };

  return (
    <section
      aria-label={t('kanban.columnLabel', { title: col.title, count: col.cards.length })}
      className={`kanban__column${dragOver ? ' kanban__column--drag-over' : ''}`}
      onDragOver={e => { e.preventDefault(); onDragOver(col.id); }}
      onDragLeave={onDragLeave}
      onDrop={e => { e.preventDefault(); onDrop(col.id); }}
    >
      <div className="kanban__col-header">
        {editTitle ? (
          <Input
            autoFocus
            aria-label={t('kanban.columnName', { title: col.title })}
            className="kanban__col-title kanban__inline-input"
            value={titleDraft}
            onChange={e => setTitleDraft(e.target.value)}
            onBlur={commitTitle}
            onKeyDown={e => { if (e.key === 'Enter') commitTitle(); if (e.key === 'Escape') { setTitleDraft(col.title); setEditTitle(false); } }}
          />
        ) : (
          // Real button: renaming used to be double-click only, unreachable
          // from the keyboard / screen reader.
          <button
            type="button"
            className="kanban__col-title kanban__col-title-button"
            aria-label={t('kanban.renameColumn', { title: col.title })}
            onClick={() => setEditTitle(true)}
          >{col.title}</button>
        )}
        <Badge className="kanban__col-count">{col.cards.length}</Badge>
        <IconButton className="kanban__col-del" size="sm" label={t('kanban.deleteColumn', { title: col.title })} onClick={onDelete} title={t('kanban.delete')}>
          <Trash2 size={12} />
        </IconButton>
      </div>

      <div className="kanban__cards">
        {col.cards.length === 0 && (
          <EmptyState
            title={t('kanban.noCards')}
            description={t('kanban.emptyColumnDescription')}
            action={(
              <Button variant="ghost" size="sm" onClick={onAddCard}>
                <Plus size={13} /> {t('kanban.addCard')}
              </Button>
            )}
          />
        )}
        {col.cards.map((card, index) => (
          <Card
            key={card.id}
            card={card}
            colId={col.id}
            index={index}
            count={col.cards.length}
            schema={schema}
            columns={columns}
            onEdit={() => onOpenCard(card)}
            onDelete={() => onDeleteCard(card.id)}
            onMoveToColumn={onMoveCard}
            onReorder={onReorderCard}
            onDragStart={onDragStart}
            onDragEnd={onDragEnd}
          />
        ))}
      </div>

      {(col.cards.length > 0 || templates.length > 0) && (
      <div className="kanban__add-row">
        <Button variant="ghost" size="sm" className="kanban__add-card" onClick={onAddCard}>
          <Plus size={13} /> {t('kanban.add')}
        </Button>
        {templates.length > 0 && (
          <div className="kanban__tpl-wrap">
            <Button
              variant="ghost"
              size="sm"
              className="kanban__tpl-btn"
              type="button"
              aria-label={t('kanban.templatesForColumn', { title: col.title })}
              aria-expanded={showTplMenu}
              onClick={() => setShowTplMenu(v => !v)}
              title={t('kanban.fromTemplate')}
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
      )}
    </section>
  );
}

/* ─── Main KanbanPad ─── */

export default function KanbanPad({ padId, data, onDataChange }: Props) {
  const { t } = useTranslation();
  const padIdRef = useRef(padId);
  padIdRef.current = padId;
  const [initialDraft] = useState(() => readStructuredPadDraftRecord<KanbanData>(padId));
  const initialData = initialDraft?.data ?? data;
  const [columns, setColumns] = useState<KanbanColumn[]>(initialData.columns ?? []);
  const [schema, setSchema] = useState<FieldDef[]>(initialData.fieldSchema ?? []);
  const [templates, setTemplates] = useState<KanbanCardTemplate[]>(initialData.cardTemplates ?? []);
  const [openCard, setOpenCard] = useState<KanbanCard | null>(null);
  const [openCardIsNew, setOpenCardIsNew] = useState(false);
  const [openCardColId, setOpenCardColId] = useState<string | null>(null);
  const [dragCard, setDragCard] = useState<{ cardId: string; fromColId: string } | null>(null);
  // Screen-reader announcement for card moves (drag & drop and the modal's
  // column picker are otherwise silent, and the modal closing drops focus).
  const [moveAnnouncement, setMoveAnnouncement] = useState('');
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
        if (padIdRef.current === savePadId) setSaveError(e instanceof Error ? e.message : t('kanban.networkError'));
      }
      });
    }, SAVE_DEBOUNCE);
  }, [padId, onDataChange, t]);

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
      if (padIdRef.current === targetPadId) setSaveError(error instanceof Error ? error.message : t('kanban.serverVersionCheckError'));
    }
  };

  const update = (cols: KanbanColumn[], sc = schema, tpls = templates) => {
    setColumns(cols); save(cols, sc, tpls);
  };

  const updateSchema = (sc: FieldDef[]) => { setSchema(sc); save(columns, sc, templates); };
  const updateTemplates = (tpls: KanbanCardTemplate[]) => { setTemplates(tpls); save(columns, schema, tpls); };

  const addColumn = () => {
    const col: KanbanColumn = { id: uid(), title: t('kanban.newColumn'), cards: [] };
    update([...columns, col]);
  };

  const updateColumn = (col: KanbanColumn) => update(columns.map(c => c.id === col.id ? col : c));
  const deleteColumn = (colId: string) => update(columns.filter(c => c.id !== colId));

  const addCard = (colId: string) => {
    const card: KanbanCard = { id: uid(), title: t('kanban.newCard'), priority: 'none', fields: [], attachments: [] };
    update(columns.map(c => c.id === colId ? { ...c, cards: [...c.cards, card] } : c));
    setOpenCard(card);
    setOpenCardIsNew(true);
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
    const target = columns.find(col => col.id === toColId);
    setMoveAnnouncement(t('kanban.cardMoved', { title: card.title || t('kanban.untitled'), column: target?.title ?? '' }));
    setOpenCard(null);
    setOpenCardIsNew(false);
    setOpenCardColId(null);
  };

  // Reorder within a column: card order IS the cards array order, the
  // same state the drag-and-drop move persists through update()/save().
  // Swapping neighbours leaves every other card's position untouched.
  const reorderCard = (colId: string, card: KanbanCard, direction: -1 | 1) => {
    const col = columns.find(c => c.id === colId);
    if (!col) return;
    const index = col.cards.findIndex(k => k.id === card.id);
    const target = index + direction;
    if (index < 0 || target < 0 || target >= col.cards.length) return;
    const cards = [...col.cards];
    [cards[index], cards[target]] = [cards[target]!, cards[index]!];
    update(columns.map(c => c.id === colId ? { ...c, cards } : c));
    setMoveAnnouncement(t('kanban.cardReordered', {
      title: card.title || t('kanban.untitled'),
      position: target + 1,
      total: col.cards.length,
      column: col.title,
    }));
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
    if (moved) {
      const target = columns.find(c => c.id === toColId);
      setMoveAnnouncement(t('kanban.cardMoved', { title: moved.title || t('kanban.untitled'), column: target?.title ?? '' }));
    }
  };

  const saveAsTemplate = (name: string, card: KanbanCard) => {
    const { id, ...rest } = card;
    const tpl: KanbanCardTemplate = { id: uid(), name, card: rest };
    updateTemplates([...templates, tpl]);
  };

  return (
    <div className="kanban" ref={boardRef}>
      <div className="visually-hidden" role="status" aria-live="polite">{moveAnnouncement}</div>
      {conflict && (
        <div role="alert" style={{ background: 'var(--ap-yellow)', color: '#000', padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>
          {draftBaselineUnknown ? t('kanban.draftNoBaseline') : t('kanban.boardModifiedElsewhere')}
          {' '}<Button variant="danger" size="sm" onClick={overwriteServerWithDraft}>{t('kanban.overwriteServerWithDraft')}</Button>
          <Button variant="ghost" size="sm" onClick={discardDraftAndLoadServer}>{t('kanban.discardDraftLoadServer')}</Button>
        </div>
      )}
      {draftRestored && !conflict && <div role="status" style={{ padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>{t('kanban.draftRecovered')} <Button size="sm" onClick={() => save(columns, schema, templates)}>{t('kanban.saveNow')}</Button></div>}
      {saveError && <div role="alert" style={{ padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>{t('kanban.saveFailed', { error: saveError })} {draftAvailable ? t('kanban.draftKeptOnDevice') : t('kanban.localCopyFailed')} <Button size="sm" onClick={() => save(columns, schema, templates)}>{t('kanban.retry')}</Button></div>}
      <div className="kanban__main">
        {/* Board */}
        <div className="kanban__board">
          {columns.map(col => (
            <Column
              key={col.id}
              col={col}
              columns={columns}
              schema={schema}
              templates={templates}
              onUpdate={updateColumn}
              onDelete={() => deleteColumn(col.id)}
              onAddCard={() => addCard(col.id)}
              onAddFromTemplate={tpl => addFromTemplate(col.id, tpl)}
              onUpdateCard={card => updateCard(col.id, card)}
              onDeleteCard={cardId => deleteCard(col.id, cardId)}
              onMoveCard={(card, toColId) => moveCardToColumn(col.id, card, toColId)}
              onReorderCard={(card, direction) => reorderCard(col.id, card, direction)}
              onDragStart={(cardId, fromColId) => setDragCard({ cardId, fromColId })}
              onDragEnd={() => { setDragCard(null); setDragOverColId(null); }}
              onDrop={handleDrop}
              dragOver={dragOverColId === col.id}
              onDragOver={setDragOverColId}
              onDragLeave={() => setDragOverColId(null)}
              onOpenCard={card => { setOpenCard(card); setOpenCardIsNew(false); setOpenCardColId(col.id); }}
            />
          ))}

          {columns.length === 0 ? (
            <div className="kanban__board-empty">
              <EmptyState
                title={t('kanban.emptyBoardTitle')}
                description={t('kanban.emptyBoardDescription')}
                action={(
                  <Button size="sm" onClick={addColumn}>
                    <Plus size={13} /> {t('kanban.addColumn')}
                  </Button>
                )}
              />
            </div>
          ) : (
            <Button variant="ghost" className="kanban__add-col" onClick={addColumn}>
              <Plus size={16} /> {t('kanban.addColumn')}
            </Button>
          )}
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
          onDelete={() => { deleteCard(openCardColId, openCard.id); setOpenCard(null); setOpenCardIsNew(false); setOpenCardColId(null); }}
          onSaveAsTemplate={saveAsTemplate}
          onSchemaChange={updateSchema}
          onClose={() => { setOpenCard(null); setOpenCardIsNew(false); setOpenCardColId(null); }}
          selectTitleOnOpen={openCardIsNew}
        />
      )}
    </div>
  );
}
