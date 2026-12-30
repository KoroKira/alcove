import React, { useState, useCallback, useRef, useEffect } from 'react';
import { createPortal } from 'react-dom';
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
import { retryStructuredSaveAfterMetadataChange, structuredBodiesEqual } from '../lib/metadataConflict';
import { useRetryOnReconnect } from '../hooks/useRetryOnReconnect';
import { useMenuKeyboard } from '../hooks/useMenuKeyboard';
import { advanceStructuredPadDraftVersion, clearStructuredPadDraft, fetchAndSnapshotStructuredPadVersion, hasStructuredPadDraft, isStructuredPadDraftStale, readStructuredPadDraftRecord, removeStructuredPadDraft, UNKNOWN_STRUCTURED_DRAFT_BASELINE, writeStructuredPadDraft } from '../lib/structuredPadDraft';
import { Badge, Button, EmptyState, IconButton, Input } from '../ui/primitives';
import { RelationsProvider, RelationEditor, BlockedBadge } from './KanbanRelations';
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

/** Labels are typed as free text ("atelier, urgent") everywhere they can
 * be edited; parsing is shared so creation and edition agree. */
export function parseLabels(raw: string): string[] {
  const seen = new Set<string>();
  const labels: string[] = [];
  for (const part of raw.split(/[,;]/)) {
    const label = part.trim();
    if (!label || seen.has(label.toLowerCase())) continue;
    seen.add(label.toLowerCase());
    labels.push(label);
  }
  return labels;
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
  const [labelsText, setLabelsText] = useState((card.labels ?? []).join(', '));
  const [selectedColumnId, setSelectedColumnId] = useState(currentColumnId);
  const [titleError, setTitleError] = useState(false);
  // Closing with unsaved edits asks first instead of silently saving
  // (Escape used to save) or silently discarding: the user picks.
  const [confirmAbandon, setConfirmAbandon] = useState(false);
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

  const buildCard = (): KanbanCard | null => {
    const title = draft.title.trim();
    if (!title) {
      setTitleError(true);
      titleRef.current?.focus();
      return null;
    }
    const labels = parseLabels(labelsText);
    const next: KanbanCard = { ...draft, title };
    if (labels.length) next.labels = labels; else delete next.labels;
    if (next.desc !== undefined && !next.desc.trim()) delete next.desc;
    return next;
  };

  const dirty = JSON.stringify({ ...draft, labels: parseLabels(labelsText) })
    !== JSON.stringify({ ...card, labels: card.labels ?? [] })
    || selectedColumnId !== currentColumnId;

  const handleSave = useCallback(() => {
    const next = buildCard();
    if (!next) return;
    if (selectedColumnId !== currentColumnId) onMoveColumn(next, selectedColumnId);
    else onSave(next);
    onClose();
    // buildCard reads the current draft/labels state on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft, labelsText, selectedColumnId, currentColumnId, onMoveColumn, onSave, onClose]);

  const requestClose = useCallback(() => {
    if (dirty) setConfirmAbandon(true);
    else onClose();
  }, [dirty, onClose]);

  const handleBackdrop = (e: React.MouseEvent<HTMLDivElement>) => {
    if (e.target === e.currentTarget) requestClose();
  };

  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        // Topmost surface wins (see Dialog): a bubble-phase listener
        // ran after the dashboard's Escape handler, closing both.
        e.preventDefault();
        e.stopPropagation();
        if (confirmAbandon) setConfirmAbandon(false);
        else requestClose();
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
  }, [requestClose, confirmAbandon]);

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

  // Portal to <body>: rendered inline, the fixed backdrop was clipped to
  // the main pane (an ancestor transform), so the sidebar and the mobile
  // bottom bar stayed clickable above the "modal" and clicks there left
  // it open with no explanation.
  return createPortal(
    <div className="card-modal__backdrop" onClick={handleBackdrop}>
      <div
        className="card-modal"
        ref={modalRef}
        role="dialog"
        aria-modal="true"
        aria-label={draft.title.trim() ? t('kanban.editCard', { title: draft.title }) : t('kanban.newCard')}
        onClick={e => e.stopPropagation()}
      >
        {/* Header: what this is + close (close asks when dirty) */}
        <div className="card-modal__header">
          <span className="card-modal__header-title">{t('kanban.editCardTitle')}</span>
          <IconButton className="card-modal__close" label={t('kanban.closeCard')} size="sm" onClick={requestClose}><X size={15} /></IconButton>
        </div>

        {confirmAbandon && (
          <div className="card-modal__abandon" role="alert">
            <span>{t('kanban.abandonConfirm')}</span>
            <span className="card-modal__abandon-actions">
              <Button size="sm" onClick={() => setConfirmAbandon(false)}>{t('kanban.keepEditing')}</Button>
              <Button variant="danger" size="sm" onClick={onClose}>{t('kanban.discardChanges')}</Button>
            </span>
          </div>
        )}

        {/* Title */}
        <textarea
          ref={titleRef}
          className="card-modal__title"
          aria-label={t('kanban.cardTitle')}
          aria-invalid={titleError || undefined}
          value={draft.title}
          onChange={e => { upd({ title: e.target.value }); setTitleError(false); }}
          onKeyDown={e => {
            // Enter saves and closes (Shift+Enter keeps the newline for
            // multi-line titles).
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              handleSave();
            }
          }}
          placeholder={t('kanban.cardTitlePlaceholder')}
          rows={2}
        />
        {titleError
          ? <p className="card-modal__error" role="alert">{t('kanban.titleRequired')}</p>
          : <p className="card-modal__hint">{t('kanban.titleHint')}</p>}

        <div className="card-modal__prop-row">
          <label className="card-modal__prop-label" htmlFor="kanban-card-column">{t('kanban.column')}</label>
          <select
            id="kanban-card-column"
            className="card-modal__column-select"
            value={selectedColumnId}
            onChange={e => setSelectedColumnId(e.target.value)}
          >
            {columns.map(column => <option key={column.id} value={column.id}>{column.title}</option>)}
          </select>
        </div>

        <div className="card-modal__prop-row">
          <label className="card-modal__prop-label" htmlFor="kanban-card-priority">{t('kanban.priority')}</label>
          <select
            id="kanban-card-priority"
            className="card-modal__column-select"
            aria-label={t('kanban.cardPriority')}
            value={draft.priority ?? 'none'}
            onChange={e => upd({ priority: e.target.value as Priority })}
            style={{ borderLeft: `3px solid ${PRIORITY_COLORS[draft.priority ?? 'none']}` }}
          >
            {PRIORITIES.map(p => <option key={p} value={p}>{priorityLabels[p]}</option>)}
          </select>
        </div>

        {/* Labels: displayed on cards since forever, editable nowhere
            until now. Free text, comma-separated, chips preview below. */}
        <div className="card-modal__prop-row card-modal__prop-row--labels">
          <label className="card-modal__prop-label" htmlFor="kanban-card-labels">{t('kanban.labels')}</label>
          <div className="card-modal__labels-edit">
            <Input
              id="kanban-card-labels"
              aria-label={t('kanban.cardLabels')}
              placeholder={t('kanban.labelsPlaceholder')}
              value={labelsText}
              onChange={e => setLabelsText(e.target.value)}
            />
            {parseLabels(labelsText).length > 0 && (
              <div className="card-modal__labels-preview">
                {parseLabels(labelsText).map(label => (
                  <span key={label} className="kanban__card-label">{label}</span>
                ))}
              </div>
            )}
          </div>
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
                onKeyDown={e => { if (e.key === 'Enter') commitNewField(); if (e.key === 'Escape') { e.stopPropagation(); setAddingField(false); } }}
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

        <RelationEditor card={card.id} columns={columns} />

        {/* Attachments */}
        <div className="card-modal__section">
          <div className="card-modal__section-label"><Paperclip size={12} /> {t('kanban.attachments')}</div>
          <AttachmentList
            attachments={draft.attachments ?? []}
            onChange={attachments => upd({ attachments })}
          />
        </div>

        {/* Footer: the two obvious exits. Saving used to be a secret
            handshake (X / Escape / click outside all saved silently). */}
        <div className="card-modal__footer">
          <div className="card-modal__footer-left">
            {showSaveTpl ? (
              <div className="card-modal__save-tpl">
                <Input
                  autoFocus aria-label={t('kanban.templateName')} placeholder={t('kanban.templateName')} value={saveTplName}
                  onChange={e => setSaveTplName(e.target.value)}
                  onKeyDown={e => {
                    if (e.key === 'Enter' && saveTplName.trim()) { const built = buildCard(); if (built) { onSaveAsTemplate(saveTplName.trim(), built); setSaveTplName(''); setShowSaveTpl(false); } }
                    if (e.key === 'Escape') { e.stopPropagation(); setShowSaveTpl(false); }
                  }}
                />
                <Button size="sm"
                  onClick={() => { if (saveTplName.trim()) { const built = buildCard(); if (built) { onSaveAsTemplate(saveTplName.trim(), built); setSaveTplName(''); setShowSaveTpl(false); } } }}>
                  {t('kanban.save')}
                </Button>
              </div>
            ) : (
              <Button variant="ghost" size="sm" onClick={() => setShowSaveTpl(true)}>
                <Bookmark size={12} /> {t('kanban.saveAsTemplate')}
              </Button>
            )}
          </div>
          <div className="card-modal__footer-actions">
            <Button variant="danger" size="sm" onClick={() => { onDelete(); onClose(); }}>
              <Trash2 size={12} /> {t('kanban.delete')}
            </Button>
            <Button variant="ghost" size="sm" onClick={requestClose}>{t('kanban.cancel')}</Button>
            <Button size="sm" onClick={handleSave}>{t('kanban.saveCard')}</Button>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}


/* ─── Card component (compact view) ─── */

interface CardProps {
  card: KanbanCard;
  colId: string;
  columns: { id: string; title: string }[];
  index: number;
  count: number;
  onEdit: (colId: string, card: KanbanCard) => void;
  onDelete: (colId: string, cardId: string) => void;
  onMoveToColumn: (colId: string, card: KanbanCard, toColId: string) => void;
  onReorder: (colId: string, card: KanbanCard, direction: -1 | 1) => void;
  onDragStart: (cardId: string, fromColId: string) => void;
  onDragEnd: () => void;
  onDragOverCard: (colId: string, index: number, position: 'before' | 'after') => void;
  dropIndicator: 'before' | 'after' | null;
  highlighted: boolean;
  schema: FieldDef[];
}

function CardView({
  card, colId, columns, index, count, onEdit, onDelete, onMoveToColumn, onReorder, onDragStart, onDragEnd, onDragOverCard, dropIndicator, highlighted, schema,
}: CardProps) {
  const { t, i18n } = useTranslation();
  // Touch move (issue #117): HTML5 drag-and-drop never fires from a finger,
  // so coarse pointers get an explicit "move to…" menu on the card itself
  // (the card dialog's column picker stays the keyboard path). The panel
  // expands inline instead of floating, so the column's scroll area can
  // never clip it on a phone.
  const [moveOpen, setMoveOpen] = useState(false);
  const moveButtonRef = useRef<HTMLButtonElement>(null);
  const moveMenuRef = useRef<HTMLDivElement>(null);
  useMenuKeyboard(moveMenuRef, moveOpen, () => setMoveOpen(false));
  const moveTargets = columns.filter(c => c.id !== colId);
  // Reorder within the column (issue #117): the menu stays open so
  // repeated taps walk the card up/down; the card keeps its React key,
  // so focus stays on the tapped button — except at the bounds, where
  // the button becomes disabled and focus would drop to <body>: hand
  // it back to the "move" button then.
  const chooseReorder = (direction: -1 | 1) => {
    onReorder(colId, card, direction);
    requestAnimationFrame(() => {
      const active = document.activeElement as HTMLButtonElement | null;
      if (!active || active === document.body || active.disabled) moveButtonRef.current?.focus();
    });
  };
  const chooseMoveTarget = (toColId: string) => {
    setMoveOpen(false);
    onMoveToColumn(colId, card, toColId);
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
      className={`kanban__card${dropIndicator ? ` kanban__card--drop-${dropIndicator}` : ''}${highlighted ? ' kanban__card--new' : ''}`}
      role="group"
      aria-label={t('kanban.cardLabel', { title: card.title || t('kanban.untitled') })}
      style={{
        borderLeftColor: card.color ? resolveCardColor(card.color) : (priority !== 'none' ? priorityColor : 'color-mix(in srgb, var(--ap-accent) 55%, transparent)'),
      }}
      draggable
      onDragStart={e => { e.stopPropagation(); onDragStart(card.id, colId); }}
      onDragEnd={onDragEnd}
      onDragOver={e => {
        // Insertion point follows the pointer half, so a card can be
        // dropped between two others (and reordered in its own column),
        // not only appended at the end of another column.
        e.preventDefault();
        e.stopPropagation();
        const rect = e.currentTarget.getBoundingClientRect();
        onDragOverCard(colId, index, e.clientY < rect.top + rect.height / 2 ? 'before' : 'after');
      }}
    >
      <div className="kanban__card-top">
        <GripVertical size={12} className="kanban__card-grip" onClick={e => e.stopPropagation()} />
        <button
          type="button"
          className="kanban__card-title kanban__card-title-button"
          data-kanban-card-button={card.id}
          data-kanban-col={columns.findIndex(c => c.id === colId)}
          data-kanban-index={index}
          aria-label={t('kanban.editCard', { title: card.title || t('kanban.untitled') })}
          onClick={() => onEdit(colId, card)}
          onKeyDown={e => {
            // Arrow keys walk the board from a card title (issue #33
            // audit 2026-12-21): Up/Down within the column,
            // Left/Right to the neighbouring column at the same
            // height (clamped), Home/End to the column ends. Focus
            // only; Enter still opens the card, the move menu and
            // the dialog column picker stay the move paths.
            if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'ArrowLeft'
              && e.key !== 'ArrowRight' && e.key !== 'Home' && e.key !== 'End') return;
            const board = e.currentTarget.closest('.kanban__board');
            if (!board) return;
            const col = columns.findIndex(c => c.id === colId);
            const cards = Array.from(board.querySelectorAll<HTMLElement>('[data-kanban-card-button]'))
              .map(el => ({ el, col: Number(el.dataset.kanbanCol), idx: Number(el.dataset.kanbanIndex) }));
            const inCol = (c: number) => cards.filter(k => k.col === c).sort((a, b) => a.idx - b.idx);
            let target: HTMLElement | undefined;
            if (e.key === 'Home') target = inCol(col)[0]?.el;
            else if (e.key === 'End') target = inCol(col).at(-1)?.el;
            else if (e.key === 'ArrowDown') target = inCol(col).find(k => k.idx > index)?.el;
            else if (e.key === 'ArrowUp') target = inCol(col).filter(k => k.idx < index).at(-1)?.el;
            else {
              const step = e.key === 'ArrowRight' ? 1 : -1;
              for (let c = col + step; c >= 0 && c < columns.length; c += step) {
                const rows = inCol(c);
                if (rows.length === 0) continue;
                target = (rows.find(k => k.idx >= index) ?? rows.at(-1))?.el;
                break;
              }
            }
            if (target) { e.preventDefault(); target.focus(); }
          }}
        >{card.title || t('kanban.untitled')}</button>
        <IconButton
          className="kanban__card-del"
          size="sm"
          label={t('kanban.deleteCard', { title: card.title || t('kanban.untitled') })}
          onClick={e => { e.stopPropagation(); onDelete(colId, card.id); }}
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
      <BlockedBadge card={card.id} />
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
              ref={moveMenuRef}
              className="kanban__card-move-menu"
              role="menu"
              aria-label={t('kanban.moveCard', { title: card.title || t('kanban.untitled') })}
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

// A board re-renders on every drag-over tick and every composer
// keystroke; without memo each of those re-rendered every card
// (measured ~44 ms per render batch on a 500-card board, fluidity
// lot 2026-12-20). Callbacks are board-level stable functions that
// read current state through refs, and `columns` is compared by
// id/title because the board passes the full columns array whose
// identity changes whenever any card moves.
const Card = React.memo(CardView, (prev, next) =>
  prev.card === next.card
  && prev.colId === next.colId
  && prev.index === next.index
  && prev.count === next.count
  && prev.dropIndicator === next.dropIndicator
  && prev.highlighted === next.highlighted
  && prev.schema === next.schema
  && prev.columns.length === next.columns.length
  && prev.columns.every((c, i) => c.id === next.columns[i]?.id && c.title === next.columns[i]?.title));

/* ─── Card composer (inline creation) ─── */

export interface ComposerDraft {
  title: string;
  desc: string;
  priority: Priority;
  labels: string;
  detailsOpen: boolean;
}

export const emptyComposerDraft = (): ComposerDraft => ({
  title: '', desc: '', priority: 'none', labels: '', detailsOpen: false,
});

/**
 * Creating a card used to insert a "Nouvelle carte" into the board (and
 * save it) before the user typed anything, then open the full edit
 * modal: Escape, a double-click or walking away all left junk cards
 * behind, and chaining several cards meant reopening the modal each
 * time. The composer creates nothing until a title is validated;
 * Enter creates and stays open, focused, for the next card.
 */
function CardComposer({
  columnTitle, draft, onDraftChange, onCreate, onClose,
}: {
  columnTitle: string;
  draft: ComposerDraft;
  onDraftChange: (draft: ComposerDraft) => void;
  onCreate: (draft: ComposerDraft, openAfter: boolean) => boolean;
  onClose: (keepDraft: boolean) => void;
}) {
  const { t } = useTranslation();
  const titleRef = useRef<HTMLTextAreaElement>(null);
  const [titleError, setTitleError] = useState(false);
  useEffect(() => { titleRef.current?.focus(); }, []);

  const priorityLabels: Record<Priority, string> = {
    none: t('kanban.priorityNone'), low: t('kanban.priorityLow'), medium: t('kanban.priorityMedium'),
    high: t('kanban.priorityHigh'), urgent: t('kanban.priorityUrgent'),
  };

  const create = (openAfter: boolean) => {
    if (!draft.title.trim()) {
      setTitleError(true);
      titleRef.current?.focus();
      return;
    }
    if (onCreate(draft, openAfter)) {
      setTitleError(false);
      if (!openAfter) titleRef.current?.focus();
    }
  };

  return (
    <div className="kanban__composer" role="group" aria-label={t('kanban.addCardToColumn', { column: columnTitle })}>
      <textarea
        ref={titleRef}
        className="kanban__composer-title"
        aria-label={t('kanban.cardTitle')}
        aria-invalid={titleError || undefined}
        placeholder={t('kanban.composerPlaceholder')}
        value={draft.title}
        rows={2}
        onChange={e => { onDraftChange({ ...draft, title: e.target.value }); setTitleError(false); }}
        onKeyDown={e => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            create(false);
          } else if (e.key === 'Escape') {
            // Close without losing the text: the draft is kept per
            // column and restored on reopen (the add button says so).
            e.preventDefault();
            e.stopPropagation();
            onClose(true);
          }
        }}
      />
      {titleError && <p className="kanban__composer-error" role="alert">{t('kanban.titleRequired')}</p>}
      {draft.detailsOpen && (
        <div className="kanban__composer-details">
          <textarea
            className="kanban__composer-desc"
            aria-label={t('kanban.cardDescription')}
            placeholder={t('kanban.addDescriptionPlaceholder')}
            value={draft.desc}
            rows={2}
            onChange={e => onDraftChange({ ...draft, desc: e.target.value })}
          />
          <div className="kanban__composer-detail-row">
            <label className="kanban__composer-detail-label" htmlFor={`composer-priority-${columnTitle}`}>{t('kanban.priority')}</label>
            <select
              id={`composer-priority-${columnTitle}`}
              className="card-modal__column-select"
              aria-label={t('kanban.cardPriority')}
              value={draft.priority}
              onChange={e => onDraftChange({ ...draft, priority: e.target.value as Priority })}
            >
              {PRIORITIES.map(p => <option key={p} value={p}>{priorityLabels[p]}</option>)}
            </select>
          </div>
          <Input
            aria-label={t('kanban.cardLabels')}
            placeholder={t('kanban.labelsPlaceholder')}
            value={draft.labels}
            onChange={e => onDraftChange({ ...draft, labels: e.target.value })}
          />
        </div>
      )}
      <div className="kanban__composer-actions">
        <Button size="sm" onClick={() => create(false)}>{t('kanban.createCard')}</Button>
        <Button
          variant="ghost" size="sm" aria-expanded={draft.detailsOpen}
          onClick={() => onDraftChange({ ...draft, detailsOpen: !draft.detailsOpen })}
        >
          {t('kanban.details')}
        </Button>
        {draft.detailsOpen && (
          <Button variant="ghost" size="sm" onClick={() => create(true)}>{t('kanban.createAndOpen')}</Button>
        )}
        <Button variant="ghost" size="sm" onClick={() => onClose(false)}>{t('kanban.cancel')}</Button>
      </div>
      <p className="kanban__composer-hint">{t('kanban.composerHint')}</p>
    </div>
  );
}

/* ─── Column component ─── */

function Column({
  col, columns, schema, templates, autoEditTitle, composerDraft, hasSavedDraft, dropIndex,
  highlightedCardId, onUpdate, onDelete, onOpenComposer, onComposerDraftChange,
  onCreateCard, onCloseComposer, onAddFromTemplate,
  onDeleteCard, onMoveCard, onReorderCard,
  onDragStart, onDragEnd, onDrop, onDragOverCard,
  dragOver, onDragOver, onDragLeave,
  onOpenCard,
}: {
  col: KanbanColumn;
  columns: { id: string; title: string }[];
  schema: FieldDef[];
  templates: KanbanCardTemplate[];
  autoEditTitle: boolean;
  composerDraft: ComposerDraft | null;
  hasSavedDraft: boolean;
  dropIndex: number | null;
  highlightedCardId: string | null;
  onUpdate: (c: KanbanColumn) => void;
  onDelete: () => void;
  onOpenComposer: () => void;
  onComposerDraftChange: (draft: ComposerDraft) => void;
  onCreateCard: (draft: ComposerDraft, openAfter: boolean) => boolean;
  onCloseComposer: (keepDraft: boolean) => void;
  onAddFromTemplate: (tpl: KanbanCardTemplate) => void;
  onDeleteCard: (colId: string, cardId: string) => void;
  onMoveCard: (colId: string, card: KanbanCard, toColId: string) => void;
  onReorderCard: (colId: string, card: KanbanCard, direction: -1 | 1) => void;
  onDragStart: (cardId: string, fromColId: string) => void;
  onDragEnd: () => void;
  onDrop: (toColId: string) => void;
  onDragOverCard: (colId: string, index: number, position: 'before' | 'after') => void;
  dragOver: boolean;
  onDragOver: (colId: string) => void;
  onDragLeave: () => void;
  onOpenCard: (colId: string, card: KanbanCard) => void;
}) {
  const { t } = useTranslation();
  const [editTitle, setEditTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState(col.title);
  const [showTplMenu, setShowTplMenu] = useState(false);
  const tplMenuRef = useRef<HTMLDivElement>(null);
  useMenuKeyboard(tplMenuRef, showTplMenu, () => setShowTplMenu(false));
  const cardsRef = useRef<HTMLDivElement>(null);
  const composerOpen = composerDraft !== null;

  // A just-created column opens straight into renaming, title selected:
  // "Nouvelle colonne" used to sit there until someone guessed the
  // title was clickable.
  useEffect(() => {
    if (autoEditTitle) { setTitleDraft(col.title); setEditTitle(true); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoEditTitle]);

  // Keep the composer (and the card just created above it) in view in a
  // full column instead of leaving the user staring at old cards.
  useEffect(() => {
    if (composerOpen && typeof cardsRef.current?.scrollTo === 'function') cardsRef.current.scrollTo({ top: cardsRef.current.scrollHeight });
  }, [composerOpen, col.cards.length]);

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
            onFocus={e => e.target.select()}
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
            onClick={() => { setTitleDraft(col.title); setEditTitle(true); }}
          >{col.title}</button>
        )}
        <Badge className="kanban__col-count">{col.cards.length}</Badge>
        {/* Same gesture at the top of the column: reachable by keyboard
            without tabbing through every card, visible in a full column. */}
        {col.cards.length > 0 && (
        <IconButton
          className="kanban__col-add" size="sm"
          label={t('kanban.newCardInColumn', { column: col.title })}
          onClick={onOpenComposer}
        >
          <Plus size={14} />
        </IconButton>
        )}
        <IconButton className="kanban__col-del" size="sm" label={t('kanban.deleteColumn', { title: col.title })} onClick={onDelete} title={t('kanban.delete')}>
          <Trash2 size={12} />
        </IconButton>
      </div>

      <div className="kanban__cards" ref={cardsRef}>
        {col.cards.length === 0 && !composerOpen && (
          <EmptyState
            title={t('kanban.noCards')}
            description={t('kanban.emptyColumnDescription')}
            action={(
              <Button variant="ghost" size="sm" aria-label={t('kanban.addCardToColumn', { column: col.title })} onClick={onOpenComposer}>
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
            highlighted={card.id === highlightedCardId}
            dropIndicator={dropIndex === index ? 'before' : dropIndex === index + 1 && index === col.cards.length - 1 ? 'after' : null}
            onEdit={onOpenCard}
            onDelete={onDeleteCard}
            onMoveToColumn={onMoveCard}
            onReorder={onReorderCard}
            onDragStart={onDragStart}
            onDragEnd={onDragEnd}
            onDragOverCard={onDragOverCard}
          />
        ))}
        {dropIndex !== null && col.cards.length === 0 && <div className="kanban__drop-line" aria-hidden />}
      </div>

      {composerOpen ? (
        <CardComposer
          columnTitle={col.title}
          draft={composerDraft}
          onDraftChange={onComposerDraftChange}
          onCreate={onCreateCard}
          onClose={onCloseComposer}
        />
      ) : (col.cards.length > 0 || templates.length > 0) && (
        <div className="kanban__add-row">
          <Button variant="ghost" size="sm" className="kanban__add-card" aria-label={t('kanban.addCardToColumn', { column: col.title })} onClick={onOpenComposer}>
            <Plus size={13} /> {t('kanban.addCard')}{hasSavedDraft ? ` · ${t('kanban.draftKeptShort')}` : ''}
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
                <div ref={tplMenuRef} className="kanban__tpl-menu" role="menu" aria-label={t('kanban.templatesForColumn', { title: col.title })}>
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
  const [initialDraft] = useState(() => {
    const draft = readStructuredPadDraftRecord<KanbanData>(padId);
    // A draft identical to the server body is our own save that landed
    // before the tab closed: not a conflict, not even a banner.
    if (draft && structuredBodiesEqual(draft.data, data)) {
      removeStructuredPadDraft(padId);
      return null;
    }
    return draft;
  });
  const initialData = initialDraft?.data ?? data;
  const [columns, setColumns] = useState<KanbanColumn[]>(initialData.columns ?? []);
  const [schema, setSchema] = useState<FieldDef[]>(initialData.fieldSchema ?? []);
  const [templates, setTemplates] = useState<KanbanCardTemplate[]>(initialData.cardTemplates ?? []);
  const [openCard, setOpenCard] = useState<KanbanCard | null>(null);
  const [openCardColId, setOpenCardColId] = useState<string | null>(null);
  const [dragCard, setDragCard] = useState<{ cardId: string; fromColId: string } | null>(null);
  // Screen-reader announcement for card moves (drag & drop and the modal's
  // column picker are otherwise silent, and the modal closing drops focus).
  const [moveAnnouncement, setMoveAnnouncement] = useState('');
  const [dragOverColId, setDragOverColId] = useState<string | null>(null);
  const [dropTarget, setDropTarget] = useState<{ colId: string; index: number } | null>(null);
  // Inline card creation: one composer open at a time, drafts kept per
  // column so closing it (Escape) never loses typed text.
  const [composerColId, setComposerColId] = useState<string | null>(null);
  const [composerDrafts, setComposerDrafts] = useState<Record<string, ComposerDraft>>({});
  const [highlightedCardId, setHighlightedCardId] = useState<string | null>(null);
  const [newColumnId, setNewColumnId] = useState<string | null>(null);
  // Deletion is immediate but reversible for a few seconds (undo bar),
  // instead of the previous silent, definitive delete.
  const [undo, setUndo] = useState<{ message: string; restore: () => void } | null>(null);
  const undoTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Visible save feedback: pending (debounce) -> saving -> saved.
  const [saveState, setSaveState] = useState<'idle' | 'pending' | 'saving' | 'saved'>('idle');
  const saveStateTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingSaveRef = useRef(false);
  const columnsRef = useRef(columns);
  columnsRef.current = columns;
  const schemaRef = useRef(schema);
  schemaRef.current = schema;
  const templatesRef = useRef(templates);
  templatesRef.current = templates;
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
  const [draftRestored, setDraftRestored] = useState(() => Boolean(initialDraft));
  const [draftBaselineUnknown, setDraftBaselineUnknown] = useState(baselineUnknown);
  const [draftAvailable, setDraftAvailable] = useState(true);
  const boardRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (saveTimer.current) clearTimeout(saveTimer.current);
    let draft = readStructuredPadDraftRecord<KanbanData>(padId);
    if (draft && structuredBodiesEqual(draft.data, data)) {
      removeStructuredPadDraft(padId);
      draft = null;
    }
    setComposerColId(null);
    setComposerDrafts({});
    setUndo(null);
    setSaveState('idle');
    pendingSaveRef.current = false;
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
    setDraftRestored(Boolean(draft));
    setDraftBaselineUnknown(isBaselineUnknown);
  }, [padId]);

  const save = useCallback((cols: KanbanColumn[], sc: FieldDef[], tpls: KanbanCardTemplate[]) => {
    const savePadId = padId;
    if (saveTimer.current) clearTimeout(saveTimer.current);
    const d: KanbanData = { columns: cols, fieldSchema: sc, cardTemplates: tpls };
    setDraftAvailable(writeStructuredPadDraft(padId, d, lastUpdatedAt.current, !baselineUnknownRef.current));
    setSaveError(null);
    pendingSaveRef.current = true;
    setSaveState('pending');
    saveTimer.current = setTimeout(() => {
      void enqueueSerializedSave(saveQueue, async () => {
      if (padIdRef.current !== savePadId) return;
      setSaveState('saving');
      const expectedUpdatedAt = lastUpdatedAt.current;
      onDataChange(d);
      try {
        let res = await apiFetch(`/api/pad/${savePadId}/data`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ data: d, expected_updated_at: expectedUpdatedAt }),
        });
        if (res.status === 409 && padIdRef.current === savePadId && allowMetadataRetry.current) {
          res = await retryStructuredSaveAfterMetadataChange(savePadId, persistedData.current, d, apiFetch) ?? res;
        }
        if (res.status === 409) {
          if (padIdRef.current === savePadId) { setConflict(true); setSaveState('idle'); }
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
          pendingSaveRef.current = false;
          setSaveState('saved');
          if (saveStateTimer.current) clearTimeout(saveStateTimer.current);
          saveStateTimer.current = setTimeout(() => setSaveState('idle'), 2500);
          setDraftRestored(false);
          baselineUnknownRef.current = false;
          setDraftBaselineUnknown(false);
          // Best-effort Dashboard card thumbnail — throttled internally, so
          // firing on every save is fine.
          if (boardRef.current) void snapshotDomPad(savePadId, boardRef.current);
        }
      } catch (e) {
        if (padIdRef.current === savePadId) {
          setSaveError(e instanceof Error ? e.message : t('kanban.networkError'));
          setSaveState('idle');
        }
      }
      });
    }, SAVE_DEBOUNCE);
  }, [padId, onDataChange, t]);

  useRetryOnReconnect(Boolean(saveError) && !conflict, () => save(columns, schema, templates));

  // Coming back to the tab (or the app) re-reads the board when nothing
  // local is in flight: a card added on the phone shows up here instead
  // of turning the next local edit into a "modified on another device"
  // conflict. Any pending save, draft or open editor skips the refresh.
  useEffect(() => {
    const refresh = async () => {
      if (document.hidden || pendingSaveRef.current || conflict) return;
      if (hasStructuredPadDraft(padId)) return;
      try {
        const res = await apiFetch(`/api/pad/${padId}`);
        if (!res.ok || padIdRef.current !== padId) return;
        const latest = await res.json() as KanbanData;
        if (!latest.updated_at || latest.updated_at === lastUpdatedAt.current) return;
        if (pendingSaveRef.current || hasStructuredPadDraft(padId)) return;
        lastUpdatedAt.current = latest.updated_at;
        persistedData.current = latest;
        allowMetadataRetry.current = true;
        setColumns(latest.columns ?? []);
        setSchema(latest.fieldSchema ?? []);
        setTemplates(latest.cardTemplates ?? []);
        onDataChange(latest);
        setMoveAnnouncement(t('kanban.boardUpdated'));
      } catch {
        // Offline or transient: the next save/conflict flow still applies.
      }
    };
    const onVisible = () => { if (!document.hidden) void refresh(); };
    window.addEventListener('focus', onVisible);
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      window.removeEventListener('focus', onVisible);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [padId, conflict, onDataChange, t]);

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

  // Ref-reading twin of update() for the stable card callbacks below:
  // memoized cards keep the callback identity they first received, so
  // it must never close over a stale columns/schema/templates.
  const updateStable = useCallback((cols: KanbanColumn[]) => {
    setColumns(cols);
    save(cols, schemaRef.current, templatesRef.current);
  }, [save]);

  const updateSchema = (sc: FieldDef[]) => { setSchema(sc); save(columns, sc, templates); };
  const updateTemplates = (tpls: KanbanCardTemplate[]) => { setTemplates(tpls); save(columns, schema, tpls); };

  const showUndo = useCallback((message: string, restore: () => void) => {
    if (undoTimer.current) clearTimeout(undoTimer.current);
    setUndo({ message, restore });
    undoTimer.current = setTimeout(() => setUndo(null), 9000);
  }, []);

  const addColumn = () => {
    const col: KanbanColumn = { id: uid(), title: t('kanban.newColumn'), cards: [] };
    setNewColumnId(col.id);
    update([...columns, col]);
  };

  const updateColumn = (col: KanbanColumn) => update(columns.map(c => c.id === col.id ? col : c));

  const deleteColumn = (colId: string) => {
    const index = columns.findIndex(c => c.id === colId);
    const removed = columns[index];
    if (!removed) return;
    update(columns.filter(c => c.id !== colId));
    if (composerColId === colId) setComposerColId(null);
    showUndo(t('kanban.columnDeleted', { title: removed.title }), () => {
      const current = columnsRef.current;
      if (current.some(c => c.id === removed.id)) return;
      const next = [...current];
      next.splice(Math.min(index, next.length), 0, removed);
      update(next);
    });
  };

  const openComposer = (colId: string) => {
    setComposerDrafts(drafts => (drafts[colId] ? drafts : { ...drafts, [colId]: emptyComposerDraft() }));
    setComposerColId(colId);
  };

  const closeComposer = (colId: string, keepDraft: boolean) => {
    if (!keepDraft) {
      setComposerDrafts(drafts => {
        const next = { ...drafts };
        delete next[colId];
        return next;
      });
    }
    setComposerColId(current => (current === colId ? null : current));
  };

  /**
   * The only place a card is born: a validated title from the composer.
   * Nothing is inserted (or saved) before that, so abandoning creation
   * leaves no "Nouvelle carte" behind. Returns false when the title is
   * empty so the composer can flag it.
   */
  const createCard = (colId: string, draft: ComposerDraft, openAfter: boolean): boolean => {
    const title = draft.title.trim();
    if (!title) return false;
    const labels = parseLabels(draft.labels);
    const card: KanbanCard = {
      id: uid(),
      title,
      ...(draft.desc.trim() ? { desc: draft.desc.trim() } : {}),
      ...(draft.priority !== 'none' ? { priority: draft.priority } : {}),
      ...(labels.length ? { labels } : {}),
      fields: [],
      attachments: [],
    };
    update(columns.map(c => c.id === colId ? { ...c, cards: [...c.cards, card] } : c));
    const column = columns.find(c => c.id === colId);
    setMoveAnnouncement(t('kanban.cardAdded', { title, column: column?.title ?? '' }));
    setHighlightedCardId(card.id);
    setTimeout(() => setHighlightedCardId(current => (current === card.id ? null : current)), 2500);
    // Reset the composer for the next card, keeping the details section
    // open if it was: chaining is the whole point.
    setComposerDrafts(drafts => ({
      ...drafts,
      [colId]: { ...emptyComposerDraft(), detailsOpen: draft.detailsOpen },
    }));
    if (openAfter) {
      setComposerColId(null);
      setOpenCard(card);
        setOpenCardColId(colId);
    }
    return true;
  };

  const addFromTemplate = (colId: string, tpl: KanbanCardTemplate) => {
    const card: KanbanCard = { ...tpl.card, id: uid() };
    update(columns.map(c => c.id === colId ? { ...c, cards: [...c.cards, card] } : c));
    setHighlightedCardId(card.id);
    setTimeout(() => setHighlightedCardId(current => (current === card.id ? null : current)), 2500);
  };

  const updateCard = useCallback((colId: string, updated: KanbanCard) => {
    const next = columnsRef.current.map(c =>
      c.id === colId ? { ...c, cards: c.cards.map(k => k.id === updated.id ? updated : k) } : c
    );
    setOpenCard(updated);
    updateStable(next);
  }, [updateStable]);

  const moveCardToColumn = useCallback((fromColId: string, card: KanbanCard, toColId: string) => {
    if (fromColId === toColId) { updateCard(fromColId, card); return; }
    const current = columnsRef.current;
    const next = current.map(col => {
      if (col.id === fromColId) return { ...col, cards: col.cards.filter(item => item.id !== card.id) };
      if (col.id === toColId) return { ...col, cards: [...col.cards, card] };
      return col;
    });
    updateStable(next);
    const target = current.find(col => col.id === toColId);
    setMoveAnnouncement(t('kanban.cardMoved', { title: card.title || t('kanban.untitled'), column: target?.title ?? '' }));
    setOpenCard(null);
    setOpenCardColId(null);
  }, [t, updateCard, updateStable]);

  // Reorder within a column: card order IS the cards array order, the
  // same state the drag-and-drop move persists through update()/save().
  // Swapping neighbours leaves every other card's position untouched.
  const reorderCard = useCallback((colId: string, card: KanbanCard, direction: -1 | 1) => {
    const current = columnsRef.current;
    const col = current.find(c => c.id === colId);
    if (!col) return;
    const index = col.cards.findIndex(k => k.id === card.id);
    const target = index + direction;
    if (index < 0 || target < 0 || target >= col.cards.length) return;
    const cards = [...col.cards];
    [cards[index], cards[target]] = [cards[target]!, cards[index]!];
    updateStable(current.map(c => c.id === colId ? { ...c, cards } : c));
    setMoveAnnouncement(t('kanban.cardReordered', {
      title: card.title || t('kanban.untitled'),
      position: target + 1,
      total: col.cards.length,
      column: col.title,
    }));
  }, [t, updateStable]);

  const deleteCard = useCallback((colId: string, cardId: string) => {
    const current = columnsRef.current;
    const column = current.find(c => c.id === colId);
    const index = column?.cards.findIndex(k => k.id === cardId) ?? -1;
    const removed = index >= 0 ? column!.cards[index] : undefined;
    if (!removed) return;
    updateStable(current.map(c => c.id === colId ? { ...c, cards: c.cards.filter(k => k.id !== cardId) } : c));
    showUndo(t('kanban.cardDeleted', { title: removed.title || t('kanban.untitled') }), () => {
      const latest = columnsRef.current;
      if (latest.some(c => c.cards.some(k => k.id === removed.id))) return;
      updateStable(latest.map(c => {
        if (c.id !== colId) return c;
        const cards = [...c.cards];
        cards.splice(Math.min(index, cards.length), 0, removed);
        return { ...c, cards };
      }));
    });
  }, [t, showUndo, updateStable]);

  /**
   * Drop at the insertion point the indicator showed — including inside
   * the source column, which used to be a no-op (dragging a card up or
   * down its own column did nothing at all).
   */
  const handleDrop = (toColId: string) => {
    if (!dragCard) return;
    const { cardId, fromColId } = dragCard;
    const targetIndex = dropTarget?.colId === toColId ? dropTarget.index : null;
    setDragCard(null); setDragOverColId(null); setDropTarget(null);
    const source = columns.find(c => c.id === fromColId);
    const moved = source?.cards.find(k => k.id === cardId);
    if (!source || !moved) return;
    const fromIndex = source.cards.findIndex(k => k.id === cardId);
    let insertAt = targetIndex ?? (columns.find(c => c.id === toColId)?.cards.length ?? 0);
    if (fromColId === toColId && insertAt > fromIndex) insertAt -= 1;
    if (fromColId === toColId && insertAt === fromIndex) return;
    const next = columns.map(col => {
      const without = col.id === fromColId ? col.cards.filter(k => k.id !== cardId) : col.cards;
      if (col.id !== toColId) return { ...col, cards: without };
      const cards = [...without];
      cards.splice(Math.max(0, Math.min(insertAt, cards.length)), 0, moved);
      return { ...col, cards };
    });
    update(next);
    const target = columns.find(c => c.id === toColId);
    setMoveAnnouncement(fromColId === toColId
      ? t('kanban.cardReordered', {
          title: moved.title || t('kanban.untitled'),
          position: insertAt + 1,
          total: source.cards.length,
          column: source.title,
        })
      : t('kanban.cardMoved', { title: moved.title || t('kanban.untitled'), column: target?.title ?? '' }));
  };

  const openCardById = useCallback((colId: string, card: KanbanCard) => {
    setOpenCard(card);
    setOpenCardColId(colId);
  }, []);
  const dragStartCard = useCallback((cardId: string, fromColId: string) => {
    setDragCard({ cardId, fromColId });
  }, []);
  const dragEndCard = useCallback(() => {
    setDragCard(null); setDragOverColId(null); setDropTarget(null);
  }, []);
  // dragover fires continuously while the pointer moves; only a real
  // target change may re-render the board (fluidity lot 2026-12-20).
  const dragOverCard = useCallback((colId: string, index: number, position: 'before' | 'after') => {
    const targetIndex = position === 'before' ? index : index + 1;
    setDragOverColId(current => (current === colId ? current : colId));
    setDropTarget(current =>
      current?.colId === colId && current.index === targetIndex
        ? current
        : { colId, index: targetIndex });
  }, []);
  const dragOverColumn = useCallback((colId: string) => {
    setDragOverColId(current => (current === colId ? current : colId));
    setDropTarget(current => (current?.colId === colId ? current : null));
  }, []);
  const dragLeaveColumn = useCallback(() => {
    setDragOverColId(null); setDropTarget(null);
  }, []);

  const saveAsTemplate = (name: string, card: KanbanCard) => {
    const { id, ...rest } = card;
    const tpl: KanbanCardTemplate = { id: uid(), name, card: rest };
    updateTemplates([...templates, tpl]);
  };

  return (
    <RelationsProvider key={padId} padId={padId}>
    <div className="kanban" ref={boardRef}>
      <div className="visually-hidden" role="status" aria-live="polite">{moveAnnouncement}</div>
      {conflict && (
        <div role="alert" style={{ background: 'var(--ap-yellow)', color: '#000', padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>
          {draftBaselineUnknown ? t('kanban.draftNoBaseline') : t('kanban.boardModifiedElsewhere')}
          {' '}{t('kanban.conflictChoiceHint')}
          {' '}<Button variant="danger" size="sm" onClick={overwriteServerWithDraft}>{t('kanban.overwriteServerWithDraft')}</Button>
          <Button variant="ghost" size="sm" onClick={discardDraftAndLoadServer}>{t('kanban.discardDraftLoadServer')}</Button>
        </div>
      )}
      {draftRestored && !conflict && <div role="status" style={{ padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>{t('kanban.draftRecovered')} <Button size="sm" onClick={() => save(columns, schema, templates)}>{t('kanban.saveNow')}</Button></div>}
      {saveError && <div role="alert" style={{ padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>{t('kanban.saveFailed', { error: saveError })} {draftAvailable ? t('kanban.draftKeptOnDevice') : t('kanban.localCopyFailed')} <Button size="sm" onClick={() => save(columns, schema, templates)}>{t('kanban.retry')}</Button></div>}
      <div className="kanban__status-row" aria-hidden={saveState === 'idle'}>
        {saveState !== 'idle' && (
          <span className="kanban__save-state">
            {saveState === 'saved' ? t('kanban.saved') : t('kanban.saving')}
          </span>
        )}
      </div>
      {undo && (
        <div className="kanban__undo" role="status">
          <span>{undo.message}</span>
          <Button
            size="sm"
            onClick={() => { undo.restore(); setUndo(null); if (undoTimer.current) clearTimeout(undoTimer.current); }}
          >
            {t('kanban.undo')}
          </Button>
          <IconButton label={t('kanban.dismissUndo')} size="sm" onClick={() => setUndo(null)}>
            <X size={13} />
          </IconButton>
        </div>
      )}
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
              autoEditTitle={col.id === newColumnId}
              composerDraft={composerColId === col.id ? (composerDrafts[col.id] ?? emptyComposerDraft()) : null}
              hasSavedDraft={composerColId !== col.id && Boolean(composerDrafts[col.id]?.title.trim())}
              dropIndex={dropTarget?.colId === col.id ? dropTarget.index : null}
              highlightedCardId={highlightedCardId}
              onUpdate={updateColumn}
              onDelete={() => deleteColumn(col.id)}
              onOpenComposer={() => openComposer(col.id)}
              onComposerDraftChange={draft => setComposerDrafts(drafts => ({ ...drafts, [col.id]: draft }))}
              onCreateCard={(draft, openAfter) => createCard(col.id, draft, openAfter)}
              onCloseComposer={keepDraft => closeComposer(col.id, keepDraft)}
              onAddFromTemplate={tpl => addFromTemplate(col.id, tpl)}
              onDeleteCard={deleteCard}
              onMoveCard={moveCardToColumn}
              onReorderCard={reorderCard}
              onDragStart={dragStartCard}
              onDragEnd={dragEndCard}
              onDrop={handleDrop}
              onDragOverCard={dragOverCard}
              dragOver={dragOverColId === col.id}
              onDragOver={dragOverColumn}
              onDragLeave={dragLeaveColumn}
              onOpenCard={openCardById}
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
          onDelete={() => { deleteCard(openCardColId, openCard.id); setOpenCard(null); setOpenCardColId(null); }}
          onSaveAsTemplate={saveAsTemplate}
          onSchemaChange={updateSchema}
          onClose={() => { setOpenCard(null); setOpenCardColId(null); }}
        />
      )}
    </div>
    </RelationsProvider>
  );
}
