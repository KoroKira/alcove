import React, { useState, useRef, useCallback, useMemo, useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { Plus, Trash2, Flag, Bookmark, X, ChevronDown } from 'lucide-react';
import { FieldValueRow, AttachmentList } from './FieldEditor';
import type { FieldDef, FieldValue, FieldType, Attachment, Priority } from './fieldTypes';
import { uid, PRIORITY_COLORS } from './fieldTypes';
import { snapshotDomPad } from '../lib/thumbnailSnapshot';
import { compareText } from '../lib/textValue';
import { enqueueSerializedSave } from '../lib/saveQueue';
import { retryStructuredSaveAfterMetadataChange } from '../lib/metadataConflict';
import { useRetryOnReconnect } from '../hooks/useRetryOnReconnect';
import { advanceStructuredPadDraftVersion, clearStructuredPadDraft, fetchAndSnapshotStructuredPadVersion, hasStructuredPadDraft, isStructuredPadDraftStale, readStructuredPadDraftRecord, removeStructuredPadDraft, UNKNOWN_STRUCTURED_DRAFT_BASELINE, writeStructuredPadDraft } from '../lib/structuredPadDraft';
import { Button, EmptyState, IconButton, Input } from '../ui/primitives';
import './GanttPad.scss';
import { apiFetch } from '../api/client';

/* ─── Types ─── */

export interface GanttTask {
  id: string;
  name: string;
  start: string;
  end: string;
  progress: number;
  color?: string;
  milestone?: boolean;
  priority?: Priority;
  assignee?: string;
  dependencies?: string[];
  fields?: FieldValue[];
  attachments?: Attachment[];
  desc?: string;
}

export interface GanttTaskTemplate {
  id: string;
  name: string;
  task: Omit<GanttTask, 'id' | 'start' | 'end'>;
}

export interface GanttData {
  tasks: GanttTask[];
  fieldSchema?: FieldDef[];
  taskTemplates?: GanttTaskTemplate[];
  updated_at?: string;
}

interface Props {
  padId: string;
  data: GanttData;
  onDataChange: (data: GanttData) => void;
}

/* ─── Utils ─── */

const today = () => new Date().toISOString().slice(0, 10);
const addDays = (d: string, n: number) => {
  const dt = new Date(d + 'T00:00:00');
  dt.setDate(dt.getDate() + n);
  return dt.toISOString().slice(0, 10);
};
const parseDate = (d: string) => new Date(d + 'T00:00:00').getTime();
const daysBetween = (a: string, b: string) => Math.round((parseDate(b) - parseDate(a)) / 86400000);

// Matte violet/neutral scale built from the --ap-* tokens (brand violet
// #534AB7 / #AFA9EC via --ap-accent/--ap-accent2), alternating violet and
// neutral so adjacent bars stay distinguishable without a rainbow.
// Stored as CSS token expressions so bars follow the active theme.
const TASK_COLORS = [
  'var(--ap-accent)',
  'var(--ap-text2)',
  'var(--ap-accent2)',
  'color-mix(in srgb, var(--ap-accent) 60%, var(--ap-text2))',
  'var(--ap-bg4)',
  'color-mix(in srgb, var(--ap-accent2) 55%, var(--ap-bg4))',
  'color-mix(in srgb, var(--ap-accent) 38%, var(--ap-bg4))',
];

// Tasks saved with the old pastel palette render in the new scale instead
// of keeping the rainbow alive; the stored value is left untouched.
const LEGACY_TASK_COLORS: Record<string, string> = {
  '#89b4fa': TASK_COLORS[3]!,
  '#cba6f7': TASK_COLORS[2]!,
  '#a6e3a1': TASK_COLORS[1]!,
  '#f9e2af': TASK_COLORS[5]!,
  '#fab387': TASK_COLORS[6]!,
  '#f38ba8': TASK_COLORS[0]!,
  '#89dceb': TASK_COLORS[4]!,
};

function resolveTaskColor(color: string | undefined, index: number): string {
  if (!color) return TASK_COLORS[index % TASK_COLORS.length]!;
  return LEGACY_TASK_COLORS[color.toLowerCase()] ?? color;
}
const SAVE_DEBOUNCE = 600;
const ROW_H = 42;
const DAY_W = 28;
const HEADER_H = 56;
const PRIORITIES: Priority[] = ['none', 'low', 'medium', 'high', 'urgent'];

/* ─── Gantt SVG chart ─── */

function GanttChart({ tasks, viewStart, viewDays, selectedId, onSelect }: {
  tasks: GanttTask[];
  viewStart: string;
  viewDays: number;
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const { i18n } = useTranslation();
  const svgW = viewDays * DAY_W;
  const svgH = HEADER_H + tasks.length * ROW_H;

  const months: { label: string; x: number; w: number }[] = [];
  let cur = new Date(viewStart + 'T00:00:00');
  const endStr = addDays(viewStart, viewDays);

  while (cur.toISOString().slice(0, 10) < endStr) {
    const monthEnd = new Date(cur.getFullYear(), cur.getMonth() + 1, 1);
    const clippedEnd = monthEnd.toISOString().slice(0, 10) < endStr ? monthEnd : new Date(endStr + 'T00:00:00');
    const offsetDays = daysBetween(viewStart, cur.toISOString().slice(0, 10));
    const widthDays = Math.ceil((clippedEnd.getTime() - cur.getTime()) / 86400000);
    months.push({
      label: cur.toLocaleDateString(i18n.language, { month: 'short', year: 'numeric' }),
      x: offsetDays * DAY_W,
      w: widthDays * DAY_W,
    });
    cur = new Date(cur.getFullYear(), cur.getMonth() + 1, 1);
  }

  const todayOffset = daysBetween(viewStart, today());

  return (
    <svg width={svgW} height={svgH} className="gantt__svg">
      <defs>
        <pattern id="day-grid" x="0" y={HEADER_H} width={DAY_W} height={ROW_H} patternUnits="userSpaceOnUse">
          <line x1={DAY_W} y1="0" x2={DAY_W} y2={ROW_H} stroke="var(--ap-bg3)" strokeOpacity="0.35" strokeWidth="1" />
        </pattern>
        <marker id="arrow" markerWidth="6" markerHeight="6" refX="3" refY="3" orient="auto">
          <path d="M0,0 L0,6 L6,3 z" fill="var(--ap-text2)" fillOpacity="0.7" />
        </marker>
      </defs>

      <rect width={svgW} height={svgH} fill="var(--ap-bg0)" />
      <rect y={HEADER_H} width={svgW} height={svgH - HEADER_H} fill="url(#day-grid)" />

      {tasks.map((_, i) => (
        <rect key={i} x={0} y={HEADER_H + i * ROW_H} width={svgW} height={ROW_H}
          fill={i % 2 === 0 ? 'var(--ap-bg1)' : 'transparent'} fillOpacity={i % 2 === 0 ? 0.55 : 1} />
      ))}

      {months.map((m, i) => (
        <g key={i}>
          <rect x={m.x} y={0} width={m.w} height={HEADER_H}
            fill={i % 2 === 0 ? 'var(--ap-bg1)' : 'var(--ap-bg2)'} />
          <line x1={m.x} y1={0} x2={m.x} y2={HEADER_H} stroke="var(--ap-bg3)" strokeWidth="1" />
          <text x={m.x + m.w / 2} y={HEADER_H / 2 + 5} fill="var(--ap-text2)"
            fontSize="11" fontWeight="600" textAnchor="middle" fontFamily="inherit">
            {m.label}
          </text>
        </g>
      ))}

      {todayOffset >= 0 && todayOffset <= viewDays && (
        <line x1={todayOffset * DAY_W} y1={0} x2={todayOffset * DAY_W} y2={svgH}
          stroke="var(--ap-accent)" strokeWidth="1.5" strokeDasharray="4 3" />
      )}

      {tasks.map((task, ti) =>
        (task.dependencies ?? []).map(depId => {
          const di = tasks.findIndex(t => t.id === depId);
          const dep = tasks[di];
          if (di < 0 || !dep) return null;
          const x1 = daysBetween(viewStart, dep.end) * DAY_W;
          const y1 = HEADER_H + di * ROW_H + ROW_H / 2;
          const x2 = daysBetween(viewStart, task.start) * DAY_W;
          const y2 = HEADER_H + ti * ROW_H + ROW_H / 2;
          return (
            <path key={`${depId}-${task.id}`}
              d={`M ${x1} ${y1} C ${(x1 + x2) / 2} ${y1}, ${(x1 + x2) / 2} ${y2}, ${x2} ${y2}`}
              stroke="var(--ap-text2)" strokeOpacity="0.55" strokeWidth="1.5" fill="none" markerEnd="url(#arrow)" />
          );
        })
      )}

      {tasks.map((task, i) => {
        const barX = daysBetween(viewStart, task.start) * DAY_W;
        const barW = Math.max(daysBetween(task.start, task.end) * DAY_W, DAY_W);
        const barY = HEADER_H + i * ROW_H + 9;
        const barH = ROW_H - 18;
        const color = resolveTaskColor(task.color, i);
        const isSelected = task.id === selectedId;

        if (task.milestone) {
          const cx = (daysBetween(viewStart, task.start) + 0.5) * DAY_W;
          const cy = HEADER_H + i * ROW_H + ROW_H / 2;
          return (
            <g key={task.id} onClick={() => onSelect(task.id)} style={{ cursor: 'pointer' }}>
              <polygon points={`${cx},${cy - 10} ${cx + 10},${cy} ${cx},${cy + 10} ${cx - 10},${cy}`}
                style={{ fill: color, stroke: isSelected ? 'var(--ap-text0)' : 'none' }}
                opacity={isSelected ? 1 : 0.9} strokeWidth="2" />
            </g>
          );
        }

        return (
          <g key={task.id} onClick={() => onSelect(task.id)} style={{ cursor: 'pointer' }}>
            {isSelected && (
              <rect x={barX - 2} y={barY - 2} width={barW + 4} height={barH + 4}
                rx={6} fill="none" stroke="var(--ap-text0)" strokeWidth="1.5" opacity={0.55} />
            )}
            <rect x={barX} y={barY} width={barW} height={barH} rx={4}
              style={{ fill: color }} opacity={0.16} />
            <rect x={barX} y={barY} width={Math.max(barW * (task.progress / 100), task.progress > 0 ? 8 : 0)}
              height={barH} rx={4} style={{ fill: color }} opacity={0.92} />
            <rect x={barX} y={barY} width={barW} height={barH} rx={4}
              fill="none" style={{ stroke: color }} strokeWidth={isSelected ? 2 : 1.5} />
            {barW > 40 && (
              <text x={barX + 7} y={barY + barH / 2 + 4} fill={task.progress >= 20 ? 'var(--ap-on-accent)' : 'var(--ap-text2)'} fontSize="10" fontWeight="600" fontFamily="inherit">
                {task.progress}%
              </text>
            )}
          </g>
        );
      })}
    </svg>
  );
}

/* ─── Task detail panel ─── */

interface TaskPanelProps {
  task: GanttTask;
  schema: FieldDef[];
  allTasks: GanttTask[];
  templates: GanttTaskTemplate[];
  onUpdate: (t: GanttTask) => void;
  onDelete: () => void;
  onSaveAsTemplate: (name: string, task: GanttTask) => void;
  onSchemaChange: (s: FieldDef[]) => void;
  onClose: () => void;
}

function TaskPanel({ task, schema, allTasks, templates, onUpdate, onDelete, onSaveAsTemplate, onSchemaChange, onClose }: TaskPanelProps) {
  const { t } = useTranslation();
  const priorityLabels: Record<Priority, string> = {
    none: t('gantt.priority.none'), low: t('gantt.priority.low'), medium: t('gantt.priority.medium'),
    high: t('gantt.priority.high'), urgent: t('gantt.priority.urgent'),
  };
  const fieldTypeLabels: Record<FieldType, string> = {
    text: t('gantt.fieldType.text'), number: t('gantt.fieldType.number'), date: t('gantt.fieldType.date'),
    select: t('gantt.fieldType.select'), checkbox: t('gantt.fieldType.checkbox'), url: t('gantt.fieldType.url'),
  };
  const colorLabels = [
    t('gantt.color.violet'), t('gantt.color.grey'), t('gantt.color.lightViolet'),
    t('gantt.color.mutedViolet'), t('gantt.color.darkGrey'), t('gantt.color.paleViolet'),
    t('gantt.color.slate'),
  ];

  const [draft, setDraft] = useState<GanttTask>({ ...task });
  const selectedColor = draft.color ? resolveTaskColor(draft.color, 0) : undefined;
  const [showSaveTpl, setShowSaveTpl] = useState(false);
  const [tplName, setTplName] = useState('');
  const [addingField, setAddingField] = useState(false);
  const [newFieldName, setNewFieldName] = useState('');
  const [newFieldType, setNewFieldType] = useState<FieldType>('text');
  const [newFieldOptions, setNewFieldOptions] = useState('');

  // A patch value of `undefined` clears the field (exactOptionalPropertyTypes:
  // Partial<GanttTask> alone would reject explicit undefined).
  const upd = (patch: { [K in keyof GanttTask]?: GanttTask[K] | undefined }) => {
    const next = { ...draft, ...patch } as GanttTask;
    for (const k of Object.keys(patch) as (keyof GanttTask)[]) {
      if (patch[k] === undefined) delete (next as Partial<GanttTask>)[k];
    }
    setDraft(next);
    onUpdate(next);
  };

  const saveTpl = () => {
    if (!tplName.trim()) return;
    onSaveAsTemplate(tplName.trim(), draft);
    setTplName(''); setShowSaveTpl(false);
  };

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

  const otherTasks = allTasks.filter(t => t.id !== task.id);

  return (
    <div className="gantt__detail" role="region" aria-label={t('gantt.detailRegionAria', { name: draft.name || t('gantt.unnamedTask') })}>
      <div className="gantt__detail-header">
        <span className="gantt__detail-label">{t('gantt.detail')}</span>
        <IconButton className="gantt__detail-close" size="sm" label={t('gantt.closeDetails')} onClick={onClose}><X size={14} /></IconButton>
      </div>

      <div className="gantt__detail-body">
        {/* Name */}
        <Input
          className="gantt__detail-title"
          aria-label={t('gantt.taskName')}
          value={draft.name}
          onChange={e => upd({ name: e.target.value })}
          placeholder={t('gantt.taskName')}
        />

        {/* Milestone toggle */}
        <div className="gantt__detail-field">
          <span className="gantt__detail-field-label">{t('gantt.type')}</span>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <label className="gantt__milestone-toggle">
              <input type="checkbox" checked={!!draft.milestone} onChange={e => upd({ milestone: e.target.checked })} />
              <Flag size={12} /> {t('gantt.milestone')}
            </label>
          </div>
        </div>

        {/* Dates */}
        {!draft.milestone && (
          <>
            <label className="gantt__detail-field">
              <span className="gantt__detail-field-label">{t('gantt.start')}</span>
              <input type="date" className="gantt__date-input"
                value={draft.start} onChange={e => upd({ start: e.target.value })} />
            </label>
            <label className="gantt__detail-field">
              <span className="gantt__detail-field-label">{t('gantt.end')}</span>
              <input type="date" className="gantt__date-input"
                value={draft.end} onChange={e => upd({ end: e.target.value })} />
            </label>
            <label className="gantt__detail-field">
              <span className="gantt__detail-field-label">{t('gantt.progress')}</span>
              <div className="gantt__detail-progress">
                <input type="range" min={0} max={100} step={5} aria-label={t('gantt.progressAria')}
                  value={draft.progress} onChange={e => upd({ progress: Number(e.target.value) })}
                  className="gantt__progress-range" />
                <span className="gantt__progress-label">{draft.progress}%</span>
              </div>
            </label>
          </>
        )}
        {draft.milestone && (
          <label className="gantt__detail-field">
            <span className="gantt__detail-field-label">{t('gantt.date')}</span>
            <input type="date" className="gantt__date-input"
              value={draft.start} onChange={e => upd({ start: e.target.value, end: e.target.value })} />
          </label>
        )}

        {/* Priority */}
        <label className="gantt__detail-field">
          <span className="gantt__detail-field-label">{t('gantt.priorityLabel')}</span>
          <select className="gantt__detail-sel"
            value={draft.priority ?? 'none'}
            onChange={e => upd({ priority: e.target.value as Priority })}
            style={{ borderLeftColor: PRIORITY_COLORS[draft.priority ?? 'none'] }}>
            {PRIORITIES.map(p => <option key={p} value={p}>{priorityLabels[p]}</option>)}
          </select>
        </label>

        {/* Assignee */}
        <label className="gantt__detail-field">
          <span className="gantt__detail-field-label">{t('gantt.assignee')}</span>
          <Input className="gantt__detail-input" value={draft.assignee ?? ''}
            onChange={e => upd({ assignee: e.target.value || undefined })}
            placeholder={t('gantt.assigneePlaceholder')} />
        </label>

        {/* Color */}
        <label className="gantt__detail-field">
          <span className="gantt__detail-field-label">{t('gantt.colorLabel')}</span>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {TASK_COLORS.map((c, index) => (
              <button key={c}
                type="button"
                aria-label={t('gantt.colorAria', { color: colorLabels[index] })}
                aria-pressed={selectedColor === c}
                style={{ background: c, width: 18, height: 18, border: selectedColor === c ? '2px solid var(--ap-text0)' : '2px solid transparent', borderRadius: '50%', cursor: 'pointer', padding: 0 }}
                onClick={() => upd({ color: c })} />
            ))}
            <button
              type="button"
              aria-label={t('gantt.noColor')}
              aria-pressed={!draft.color}
              style={{ background: 'var(--ap-bg3)', width: 18, height: 18, border: !draft.color ? '2px solid var(--ap-text0)' : '2px solid transparent', borderRadius: '50%', cursor: 'pointer', padding: 0, fontSize: 10, color: 'var(--ap-text2)' }}
              onClick={() => upd({ color: undefined })}>
              ✕
            </button>
          </div>
        </label>

        {/* Dependencies */}
        {otherTasks.length > 0 && (
          <div className="gantt__detail-field gantt__detail-field--col">
            <span className="gantt__detail-field-label">{t('gantt.dependencies')}</span>
            <div className="gantt__detail-deps">
              {otherTasks.map(t => (
                <label key={t.id} className="gantt__detail-dep">
                  <input type="checkbox"
                    checked={(draft.dependencies ?? []).includes(t.id)}
                    onChange={e => {
                      const deps = draft.dependencies ?? [];
                      upd({ dependencies: e.target.checked ? [...deps, t.id] : deps.filter(d => d !== t.id) });
                    }} />
                  {t.name}
                </label>
              ))}
            </div>
          </div>
        )}

        {/* Description */}
        <div className="gantt__detail-field gantt__detail-field--col">
          <span className="gantt__detail-field-label">{t('gantt.description')}</span>
          <textarea className="gantt__detail-textarea" aria-label={t('gantt.descriptionAria')}
            value={draft.desc ?? ''}
            onChange={e => upd({ desc: e.target.value || undefined })}
            placeholder={t('gantt.descriptionPlaceholder')} rows={3} />
        </div>

        {/* Custom fields + inline add */}
        <div className="gantt__detail-field gantt__detail-field--col">
          <span className="gantt__detail-field-label">{t('gantt.properties')}</span>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {schema.map(field => (
              <FieldValueRow key={field.id} field={field}
                values={draft.fields ?? []}
                onChange={fields => upd({ fields })} />
            ))}
            {addingField ? (
              <div className="gantt__add-field-form">
                <Input autoFocus aria-label={t('gantt.propertyName')} placeholder={t('gantt.propertyName')}
                  value={newFieldName} onChange={e => setNewFieldName(e.target.value)}
                  className="gantt__detail-input"
                  onKeyDown={e => { if (e.key === 'Enter') commitNewField(); if (e.key === 'Escape') setAddingField(false); }} />
                <select aria-label={t('gantt.propertyType')} value={newFieldType} onChange={e => setNewFieldType(e.target.value as FieldType)}
                  className="gantt__detail-sel" style={{ borderLeft: 'none' }}>
                  {(Object.keys(fieldTypeLabels) as FieldType[]).map(ft => (
                    <option key={ft} value={ft}>{fieldTypeLabels[ft]}</option>
                  ))}
                </select>
                {newFieldType === 'select' && (
                  <Input aria-label={t('gantt.propertyOptions')} placeholder={t('gantt.propertyOptionsPlaceholder')}
                    value={newFieldOptions} onChange={e => setNewFieldOptions(e.target.value)}
                    className="gantt__detail-input" />
                )}
                <div style={{ display: 'flex', gap: 'var(--ap-space-2)' }}>
                  <Button size="sm" onClick={commitNewField}>{t('gantt.add')}</Button>
                  <Button variant="ghost" size="sm" onClick={() => setAddingField(false)}>{t('gantt.cancel')}</Button>
                </div>
              </div>
            ) : (
              <Button variant="ghost" size="sm" className="gantt__add-prop-btn" onClick={() => setAddingField(true)}>
                <Plus size={11} /> {t('gantt.addProperty')}
              </Button>
            )}
          </div>
        </div>

        {/* Attachments */}
        <div className="gantt__detail-field gantt__detail-field--col">
          <span className="gantt__detail-field-label">{t('gantt.attachments')}</span>
          <AttachmentList
            attachments={draft.attachments ?? []}
            onChange={attachments => upd({ attachments })} />
        </div>
      </div>

      {/* Footer */}
      <div className="gantt__detail-footer">
        {showSaveTpl ? (
          <div style={{ display: 'flex', gap: 'var(--ap-space-2)', flex: 1 }}>
            <Input autoFocus aria-label={t('gantt.templateName')} placeholder={t('gantt.templateName')} value={tplName}
              onChange={e => setTplName(e.target.value)} className="gantt__detail-input"
              style={{ flex: 1 }}
              onKeyDown={e => { if (e.key === 'Enter') saveTpl(); if (e.key === 'Escape') setShowSaveTpl(false); }} />
            <Button variant="ghost" size="sm" onClick={saveTpl}>{t('gantt.ok')}</Button>
          </div>
        ) : (
          <Button variant="ghost" size="sm" onClick={() => setShowSaveTpl(true)}>
            <Bookmark size={11} /> {t('gantt.template')}
          </Button>
        )}
        <Button variant="danger" size="sm" onClick={onDelete}>
          <Trash2 size={12} /> {t('gantt.delete')}
        </Button>
      </div>
    </div>
  );
}

/* ─── Main GanttPad ─── */

export default function GanttPad({ padId, data, onDataChange }: Props) {
  const { t } = useTranslation();
  const priorityLabels: Record<Priority, string> = {
    none: t('gantt.priority.none'), low: t('gantt.priority.low'), medium: t('gantt.priority.medium'),
    high: t('gantt.priority.high'), urgent: t('gantt.priority.urgent'),
  };
  const padIdRef = useRef(padId);
  padIdRef.current = padId;
  const [initialDraft] = useState(() => readStructuredPadDraftRecord<GanttData>(padId));
  const initialData = initialDraft?.data ?? data;
  const [tasks, setTasks] = useState<GanttTask[]>(initialData.tasks ?? []);
  const [schema, setSchema] = useState<FieldDef[]>(initialData.fieldSchema ?? []);
  const [templates, setTemplates] = useState<GanttTaskTemplate[]>(initialData.taskTemplates ?? []);
  const [viewOffset, setViewOffset] = useState(-7);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [showTplMenu, setShowTplMenu] = useState(false);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const saveQueue = useRef<Promise<void>>(Promise.resolve());
  const baselineUnknown = Boolean(initialDraft && (!initialDraft.baselineKnown || !initialDraft.expectedUpdatedAt));
  const initialConflict = Boolean(initialDraft && isStructuredPadDraftStale(initialDraft, data.updated_at ?? null));
  const baselineUnknownRef = useRef(baselineUnknown);
  const lastUpdatedAt = useRef<string | null>(initialDraft ? (initialDraft.baselineKnown ? initialDraft.expectedUpdatedAt : UNKNOWN_STRUCTURED_DRAFT_BASELINE) : (data.updated_at ?? null));
  const persistedData = useRef<GanttData>(data);
  const allowMetadataRetry = useRef(!initialDraft);
  const [conflict, setConflict] = useState(initialConflict);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [draftRestored, setDraftRestored] = useState(() => hasStructuredPadDraft(padId));
  const [draftBaselineUnknown, setDraftBaselineUnknown] = useState(baselineUnknown);
  const [draftAvailable, setDraftAvailable] = useState(true);
  const boardRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (saveTimer.current) clearTimeout(saveTimer.current);
    const draft = readStructuredPadDraftRecord<GanttData>(padId);
    persistedData.current = data;
    allowMetadataRetry.current = !draft;
    const restored = draft?.data ?? data;
    setTasks(restored.tasks ?? []);
    setSchema(restored.fieldSchema ?? []);
    setTemplates(restored.taskTemplates ?? []);
    const isBaselineUnknown = Boolean(draft && (!draft.baselineKnown || !draft.expectedUpdatedAt));
    baselineUnknownRef.current = isBaselineUnknown;
    lastUpdatedAt.current = draft ? (draft.baselineKnown ? draft.expectedUpdatedAt : UNKNOWN_STRUCTURED_DRAFT_BASELINE) : (data.updated_at ?? null);
    setConflict(Boolean(draft && isStructuredPadDraftStale(draft, data.updated_at ?? null)));
    setSaveError(null);
    setDraftRestored(hasStructuredPadDraft(padId));
    setDraftBaselineUnknown(isBaselineUnknown);
  }, [padId]);

  const save = useCallback((nextTasks: GanttTask[], sc: FieldDef[], tpls: GanttTaskTemplate[]) => {
    const savePadId = padId;
    if (saveTimer.current) clearTimeout(saveTimer.current);
    const d: GanttData = { tasks: nextTasks, fieldSchema: sc, taskTemplates: tpls };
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
          res = await retryStructuredSaveAfterMetadataChange(savePadId, persistedData.current, d, apiFetch) ?? res;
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
          if (boardRef.current) void snapshotDomPad(savePadId, boardRef.current);
        }
      } catch (e) {
        if (padIdRef.current === savePadId) setSaveError(e instanceof Error ? e.message : t('gantt.networkError'));
      }
      });
    }, SAVE_DEBOUNCE);
  }, [padId, onDataChange, t]);

  useRetryOnReconnect(Boolean(saveError) && !conflict, () => save(tasks, schema, templates));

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
      save(tasks, schema, templates);
    } catch (error) {
      if (padIdRef.current === targetPadId) setSaveError(error instanceof Error ? error.message : t('gantt.serverVersionCheckError'));
    }
  };

  const update = (t: GanttTask[], sc = schema, tpls = templates) => { setTasks(t); save(t, sc, tpls); };
  const updateSchema = (sc: FieldDef[]) => { setSchema(sc); save(tasks, sc, templates); };
  const updateTemplates = (tpls: GanttTaskTemplate[]) => { setTemplates(tpls); save(tasks, schema, tpls); };

  const addTask = () => {
    const task: GanttTask = {
      id: uid(), name: t('gantt.defaultTaskName'),
      start: addDays(today(), viewOffset + 7),
      end: addDays(today(), viewOffset + 14),
      progress: 0, priority: 'none', fields: [], attachments: [],
    };
    update([...tasks, task]);
    setSelectedId(task.id);
  };

  const addMilestone = () => {
    const d = addDays(today(), viewOffset + 14);
    const task: GanttTask = {
      id: uid(), name: t('gantt.defaultMilestoneName'), start: d, end: d,
      progress: 0, milestone: true, priority: 'none', fields: [], attachments: [],
    };
    update([...tasks, task]);
    setSelectedId(task.id);
  };

  const addFromTemplate = (tpl: GanttTaskTemplate) => {
    const d = addDays(today(), viewOffset + 7);
    const t: GanttTask = {
      ...tpl.task, id: uid(), start: d, end: addDays(d, 7),
    };
    update([...tasks, t]);
    setSelectedId(t.id);
  };

  const saveAsTemplate = (name: string, task: GanttTask) => {
    const { id, start, end, ...rest } = task;
    const tpl: GanttTaskTemplate = { id: uid(), name, task: rest };
    updateTemplates([...templates, tpl]);
  };

  const selectedTask = tasks.find(t => t.id === selectedId) ?? null;
  const viewStart = addDays(today(), viewOffset);
  const viewDays = 90;
  const viewEnd = addDays(viewStart, viewDays);
  // Tasks exist but none overlaps the visible window: the chart used to be
  // a blank grid with no explanation. Offer a jump to the first task.
  const hasVisibleTask = tasks.some(task => task.end >= viewStart && task.start < viewEnd);
  const jumpToFirstTask = () => {
    const first = [...tasks].sort((a, b) => compareText(a.start, b.start))[0];
    if (first) setViewOffset(daysBetween(today(), first.start) - 7);
  };

  return (
    <div className="gantt" ref={boardRef}>
      {conflict && (
        <div role="alert" style={{ background: 'var(--ap-yellow)', color: '#000', padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>
          {draftBaselineUnknown ? t('gantt.conflictUnknownBaseline') : t('gantt.conflictModifiedElsewhere')}
          {' '}<Button variant="danger" size="sm" onClick={overwriteServerWithDraft}>{t('gantt.overwriteServer')}</Button>
          <Button variant="ghost" size="sm" onClick={discardDraftAndLoadServer}>{t('gantt.discardDraft')}</Button>
        </div>
      )}
      {draftRestored && !conflict && <div role="status" style={{ padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>{t('gantt.draftRestored')} <Button size="sm" onClick={() => save(tasks, schema, templates)}>{t('gantt.saveNow')}</Button></div>}
      {saveError && <div role="alert" style={{ padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>{t('gantt.saveFailed', { error: saveError })} {draftAvailable ? t('gantt.draftKept') : t('gantt.draftLocalFailed')} <Button size="sm" onClick={() => save(tasks, schema, templates)}>{t('gantt.retry')}</Button></div>}
      {/* Toolbar */}
      <div className="gantt__toolbar">
        <div className="gantt__toolbar-left">
          <Button size="sm" onClick={addTask}><Plus size={13} /> {t('gantt.task')}</Button>
          <Button variant="ghost" size="sm" onClick={addMilestone}><Flag size={12} /> {t('gantt.milestone')}</Button>
          {templates.length > 0 && (
            <div style={{ position: 'relative' }}>
              <Button variant="ghost" size="sm"
                onClick={() => setShowTplMenu(v => !v)}>
                <Bookmark size={12} /> {t('gantt.templates')} <ChevronDown size={10} />
              </Button>
              {showTplMenu && (
                <div className="gantt__tpl-menu">
                  {templates.map(tpl => (
                    <Button key={tpl.id} variant="ghost" size="sm" className="gantt__tpl-item"
                      onClick={() => { addFromTemplate(tpl); setShowTplMenu(false); }}>
                      {tpl.name}
                    </Button>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
        <div className="gantt__toolbar-nav">
          <Button variant="ghost" size="sm" onClick={() => setViewOffset(v => v - 30)}>{t('gantt.prev30Days')}</Button>
          <Button variant="ghost" size="sm" onClick={() => setViewOffset(0)}>{t('gantt.today')}</Button>
          <Button variant="ghost" size="sm" onClick={() => setViewOffset(v => v + 30)}>{t('gantt.next30Days')}</Button>
        </div>
      </div>

      {/* Main layout */}
      <div className="gantt__body">
        {/* Left: task list */}
        <div className="gantt__labels">
          <div className="gantt__labels-header">{t('gantt.tasks')}</div>
          {tasks.map(task => (
            <div
              key={task.id}
              className={`gantt__row${selectedId === task.id ? ' gantt__row--selected' : ''}`}
              role="button"
              tabIndex={0}
              aria-label={t('gantt.openTaskDetailsAria', { name: task.name })}
              aria-pressed={selectedId === task.id}
              onClick={() => setSelectedId(task.id === selectedId ? null : task.id)}
              onKeyDown={event => {
                if (event.key === 'Enter' || event.key === ' ') {
                  event.preventDefault();
                  setSelectedId(task.id === selectedId ? null : task.id);
                } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp' || event.key === 'Home' || event.key === 'End') {
                  // Walk the task list like the sidebar file list: the rows
                  // were Tab stops with Enter/Space only and the arrows did
                  // nothing, so reaching the 30th task meant 30 Tabs
                  // (issue #33 audit 2026-12-21). Focus only, never
                  // selection: Enter opens the detail.
                  const list = event.currentTarget.closest('.gantt__labels');
                  const rows = list
                    ? Array.from(list.querySelectorAll<HTMLElement>('.gantt__row'))
                    : [];
                  const at = rows.indexOf(event.currentTarget);
                  if (at === -1 || rows.length === 0) return;
                  event.preventDefault();
                  const next =
                    event.key === 'Home' ? 0
                    : event.key === 'End' ? rows.length - 1
                    : event.key === 'ArrowDown' ? Math.min(at + 1, rows.length - 1)
                    : Math.max(at - 1, 0);
                  rows[next]?.focus();
                }
              }}
            >
              <div className="gantt__row-info">
                {task.milestone && <Flag size={11} className="gantt__milestone-icon" />}
                <span className="gantt__row-name-text">{task.name}</span>
                {task.priority && task.priority !== 'none' && (
                  <span className="gantt__row-priority"
                    style={{ background: `color-mix(in srgb, ${PRIORITY_COLORS[task.priority]} 16%, transparent)`, color: `color-mix(in srgb, ${PRIORITY_COLORS[task.priority]} 78%, var(--ap-text0))` }}>
                    {priorityLabels[task.priority]}
                  </span>
                )}
              </div>
              <div className="gantt__row-dates-compact">
                <span>{task.start}</span>
                {!task.milestone && <><span>→</span><span>{task.end}</span></>}
              </div>
            </div>
          ))}
        </div>

        {/* Center: chart */}
        <div className="gantt__chart-wrap">
          <div className="gantt__chart-scroll">
            <GanttChart
              tasks={tasks}
              viewStart={viewStart}
              viewDays={viewDays}
              selectedId={selectedId}
              onSelect={id => setSelectedId(id === selectedId ? null : id)}
            />
          </div>
          {tasks.length > 0 && !hasVisibleTask && (
            <div className="gantt__empty">
              <div className="gantt__empty-card">
                <EmptyState
                  title={t('gantt.emptyPeriodTitle')}
                  description={t('gantt.emptyPeriodDescription')}
                  action={(
                    <span className="gantt__empty-actions">
                      <Button size="sm" onClick={jumpToFirstTask}>{t('gantt.emptyPeriodAction')}</Button>
                      <Button variant="ghost" size="sm" onClick={() => setViewOffset(0)}>{t('gantt.today')}</Button>
                    </span>
                  )}
                />
              </div>
            </div>
          )}
          {tasks.length === 0 && (
            <div className="gantt__empty">
              <div className="gantt__empty-card">
                <EmptyState
                  title={t('gantt.emptyTitle')}
                  description={t('gantt.emptyDescription')}
                  action={(
                    <span className="gantt__empty-actions">
                      <Button size="sm" onClick={addTask}><Plus size={13} /> {t('gantt.addTask')}</Button>
                      <Button variant="ghost" size="sm" onClick={addMilestone}><Flag size={12} /> {t('gantt.addMilestone')}</Button>
                    </span>
                  )}
                />
              </div>
            </div>
          )}
        </div>

        {/* Right: task detail panel */}
        {selectedTask && (
          <TaskPanel
            task={selectedTask}
            schema={schema}
            allTasks={tasks}
            templates={templates}
            onUpdate={updated => update(tasks.map(t => t.id === updated.id ? updated : t))}
            onDelete={() => {
              update(tasks.filter(t => t.id !== selectedTask.id));
              setSelectedId(null);
            }}
            onSaveAsTemplate={saveAsTemplate}
            onSchemaChange={updateSchema}
            onClose={() => setSelectedId(null)}
          />
        )}
      </div>
    </div>
  );
}
