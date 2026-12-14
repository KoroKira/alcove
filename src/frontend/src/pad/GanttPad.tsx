import React, { useState, useRef, useCallback, useMemo, useEffect } from 'react';
import { Plus, Trash2, Flag, Bookmark, X, ChevronDown } from 'lucide-react';
import { FieldValueRow, AttachmentList } from './FieldEditor';
import type { FieldDef, FieldValue, FieldType, Attachment, Priority } from './fieldTypes';
import { uid, PRIORITY_LABELS, PRIORITY_COLORS, FIELD_TYPE_LABELS } from './fieldTypes';
import { snapshotDomPad } from '../lib/thumbnailSnapshot';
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

const TASK_COLORS = ['#89b4fa', '#cba6f7', '#a6e3a1', '#f9e2af', '#fab387', '#f38ba8', '#89dceb'];
const TASK_COLOR_LABELS = ['Bleu', 'Violet', 'Vert', 'Jaune', 'Orange', 'Rose', 'Cyan'];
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
      label: cur.toLocaleDateString('fr-FR', { month: 'short', year: 'numeric' }),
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
          <line x1={DAY_W} y1="0" x2={DAY_W} y2={ROW_H} stroke="rgba(69,71,90,0.4)" strokeWidth="1" />
        </pattern>
        <marker id="arrow" markerWidth="6" markerHeight="6" refX="3" refY="3" orient="auto">
          <path d="M0,0 L0,6 L6,3 z" fill="rgba(137,180,250,0.6)" />
        </marker>
      </defs>

      <rect width={svgW} height={svgH} fill="var(--ap-bg0)" />
      <rect y={HEADER_H} width={svgW} height={svgH - HEADER_H} fill="url(#day-grid)" />

      {tasks.map((_, i) => (
        <rect key={i} x={0} y={HEADER_H + i * ROW_H} width={svgW} height={ROW_H}
          fill={i % 2 === 0 ? 'rgba(49,50,68,0.35)' : 'transparent'} />
      ))}

      {months.map((m, i) => (
        <g key={i}>
          <rect x={m.x} y={0} width={m.w} height={HEADER_H}
            fill={i % 2 === 0 ? 'var(--ap-bg2)' : 'var(--ap-bg3)'} />
          <line x1={m.x} y1={0} x2={m.x} y2={HEADER_H} stroke="var(--ap-bg3)" strokeWidth="1" />
          <text x={m.x + m.w / 2} y={HEADER_H / 2 + 5} fill="var(--ap-text2)"
            fontSize="11" fontWeight="600" textAnchor="middle" fontFamily="inherit">
            {m.label}
          </text>
        </g>
      ))}

      {todayOffset >= 0 && todayOffset <= viewDays && (
        <line x1={todayOffset * DAY_W} y1={0} x2={todayOffset * DAY_W} y2={svgH}
          stroke="#f38ba8" strokeWidth="1.5" strokeDasharray="4 3" />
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
              stroke="rgba(137,180,250,0.5)" strokeWidth="1.5" fill="none" markerEnd="url(#arrow)" />
          );
        })
      )}

      {tasks.map((task, i) => {
        const barX = daysBetween(viewStart, task.start) * DAY_W;
        const barW = Math.max(daysBetween(task.start, task.end) * DAY_W, DAY_W);
        const barY = HEADER_H + i * ROW_H + 9;
        const barH = ROW_H - 18;
        const color = task.color || TASK_COLORS[i % TASK_COLORS.length];
        const isSelected = task.id === selectedId;

        if (task.milestone) {
          const cx = (daysBetween(viewStart, task.start) + 0.5) * DAY_W;
          const cy = HEADER_H + i * ROW_H + ROW_H / 2;
          return (
            <g key={task.id} onClick={() => onSelect(task.id)} style={{ cursor: 'pointer' }}>
              <polygon points={`${cx},${cy - 10} ${cx + 10},${cy} ${cx},${cy + 10} ${cx - 10},${cy}`}
                fill={color} opacity={isSelected ? 1 : 0.85}
                stroke={isSelected ? 'white' : 'none'} strokeWidth="2" />
            </g>
          );
        }

        return (
          <g key={task.id} onClick={() => onSelect(task.id)} style={{ cursor: 'pointer' }}>
            {isSelected && (
              <rect x={barX - 2} y={barY - 2} width={barW + 4} height={barH + 4}
                rx={7} fill="none" stroke="white" strokeWidth="1.5" opacity={0.6} />
            )}
            <rect x={barX} y={barY} width={barW} height={barH} rx={5} fill={color} opacity={0.2} />
            <rect x={barX} y={barY} width={Math.max(barW * (task.progress / 100), task.progress > 0 ? 8 : 0)}
              height={barH} rx={5} fill={color} opacity={0.85} />
            <rect x={barX} y={barY} width={barW} height={barH} rx={5}
              fill="none" stroke={color} strokeWidth={isSelected ? 2 : 1.5} />
            {barW > 40 && (
              <text x={barX + 7} y={barY + barH / 2 + 4} fill="white" fontSize="10" fontWeight="600" fontFamily="inherit">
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
  const [draft, setDraft] = useState<GanttTask>({ ...task });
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
    <div className="gantt__detail" role="region" aria-label={`Détails de la tâche ${draft.name || 'sans nom'}`}>
      <div className="gantt__detail-header">
        <span className="gantt__detail-label">Détail</span>
        <IconButton className="gantt__detail-close" size="sm" label="Fermer les détails de la tâche" onClick={onClose}><X size={14} /></IconButton>
      </div>

      <div className="gantt__detail-body">
        {/* Name */}
        <Input
          className="gantt__detail-title"
          aria-label="Nom de la tâche"
          value={draft.name}
          onChange={e => upd({ name: e.target.value })}
          placeholder="Nom de la tâche"
        />

        {/* Milestone toggle */}
        <div className="gantt__detail-field">
          <span className="gantt__detail-field-label">Type</span>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <label className="gantt__milestone-toggle">
              <input type="checkbox" checked={!!draft.milestone} onChange={e => upd({ milestone: e.target.checked })} />
              <Flag size={12} /> Jalon
            </label>
          </div>
        </div>

        {/* Dates */}
        {!draft.milestone && (
          <>
            <label className="gantt__detail-field">
              <span className="gantt__detail-field-label">Début</span>
              <input type="date" className="gantt__date-input"
                value={draft.start} onChange={e => upd({ start: e.target.value })} />
            </label>
            <label className="gantt__detail-field">
              <span className="gantt__detail-field-label">Fin</span>
              <input type="date" className="gantt__date-input"
                value={draft.end} onChange={e => upd({ end: e.target.value })} />
            </label>
            <label className="gantt__detail-field">
              <span className="gantt__detail-field-label">Avancement</span>
              <div className="gantt__detail-progress">
                <input type="range" min={0} max={100} step={5} aria-label="Avancement de la tâche"
                  value={draft.progress} onChange={e => upd({ progress: Number(e.target.value) })}
                  className="gantt__progress-range" />
                <span className="gantt__progress-label">{draft.progress}%</span>
              </div>
            </label>
          </>
        )}
        {draft.milestone && (
          <label className="gantt__detail-field">
            <span className="gantt__detail-field-label">Date</span>
            <input type="date" className="gantt__date-input"
              value={draft.start} onChange={e => upd({ start: e.target.value, end: e.target.value })} />
          </label>
        )}

        {/* Priority */}
        <label className="gantt__detail-field">
          <span className="gantt__detail-field-label">Priorité</span>
          <select className="gantt__detail-sel"
            value={draft.priority ?? 'none'}
            onChange={e => upd({ priority: e.target.value as Priority })}
            style={{ borderLeftColor: PRIORITY_COLORS[draft.priority ?? 'none'] }}>
            {PRIORITIES.map(p => <option key={p} value={p}>{PRIORITY_LABELS[p]}</option>)}
          </select>
        </label>

        {/* Assignee */}
        <label className="gantt__detail-field">
          <span className="gantt__detail-field-label">Assigné à</span>
          <Input className="gantt__detail-input" value={draft.assignee ?? ''}
            onChange={e => upd({ assignee: e.target.value || undefined })}
            placeholder="Nom…" />
        </label>

        {/* Color */}
        <label className="gantt__detail-field">
          <span className="gantt__detail-field-label">Couleur</span>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {TASK_COLORS.map((c, index) => (
              <button key={c}
                type="button"
                aria-label={`Couleur ${TASK_COLOR_LABELS[index]}`}
                aria-pressed={draft.color === c}
                style={{ background: c, width: 18, height: 18, border: draft.color === c ? '2px solid white' : '2px solid transparent', borderRadius: '50%', cursor: 'pointer', padding: 0 }}
                onClick={() => upd({ color: c })} />
            ))}
            <button
              type="button"
              aria-label="Sans couleur"
              aria-pressed={!draft.color}
              style={{ background: 'var(--ap-bg3)', width: 18, height: 18, border: !draft.color ? '2px solid white' : '2px solid transparent', borderRadius: '50%', cursor: 'pointer', padding: 0, fontSize: 10, color: 'var(--ap-text2)' }}
              onClick={() => upd({ color: undefined })}>
              ✕
            </button>
          </div>
        </label>

        {/* Dependencies */}
        {otherTasks.length > 0 && (
          <div className="gantt__detail-field gantt__detail-field--col">
            <span className="gantt__detail-field-label">Dépendances</span>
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
          <span className="gantt__detail-field-label">Description</span>
          <textarea className="gantt__detail-textarea" aria-label="Description de la tâche"
            value={draft.desc ?? ''}
            onChange={e => upd({ desc: e.target.value || undefined })}
            placeholder="Notes…" rows={3} />
        </div>

        {/* Custom fields + inline add */}
        <div className="gantt__detail-field gantt__detail-field--col">
          <span className="gantt__detail-field-label">Propriétés</span>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {schema.map(field => (
              <FieldValueRow key={field.id} field={field}
                values={draft.fields ?? []}
                onChange={fields => upd({ fields })} />
            ))}
            {addingField ? (
              <div className="gantt__add-field-form">
                <Input autoFocus aria-label="Nom de la propriété" placeholder="Nom de la propriété"
                  value={newFieldName} onChange={e => setNewFieldName(e.target.value)}
                  className="gantt__detail-input"
                  onKeyDown={e => { if (e.key === 'Enter') commitNewField(); if (e.key === 'Escape') setAddingField(false); }} />
                <select aria-label="Type de propriété" value={newFieldType} onChange={e => setNewFieldType(e.target.value as FieldType)}
                  className="gantt__detail-sel" style={{ borderLeft: 'none' }}>
                  {(Object.keys(FIELD_TYPE_LABELS) as FieldType[]).map(t => (
                    <option key={t} value={t}>{FIELD_TYPE_LABELS[t]}</option>
                  ))}
                </select>
                {newFieldType === 'select' && (
                  <Input aria-label="Options de la propriété" placeholder="Options, séparées par virgule"
                    value={newFieldOptions} onChange={e => setNewFieldOptions(e.target.value)}
                    className="gantt__detail-input" />
                )}
                <div style={{ display: 'flex', gap: 'var(--ap-space-2)' }}>
                  <Button size="sm" onClick={commitNewField}>Ajouter</Button>
                  <Button variant="ghost" size="sm" onClick={() => setAddingField(false)}>Annuler</Button>
                </div>
              </div>
            ) : (
              <Button variant="ghost" size="sm" className="gantt__add-prop-btn" onClick={() => setAddingField(true)}>
                <Plus size={11} /> Ajouter une propriété
              </Button>
            )}
          </div>
        </div>

        {/* Attachments */}
        <div className="gantt__detail-field gantt__detail-field--col">
          <span className="gantt__detail-field-label">Pièces jointes</span>
          <AttachmentList
            attachments={draft.attachments ?? []}
            onChange={attachments => upd({ attachments })} />
        </div>
      </div>

      {/* Footer */}
      <div className="gantt__detail-footer">
        {showSaveTpl ? (
          <div style={{ display: 'flex', gap: 'var(--ap-space-2)', flex: 1 }}>
            <Input autoFocus aria-label="Nom du modèle" placeholder="Nom du modèle" value={tplName}
              onChange={e => setTplName(e.target.value)} className="gantt__detail-input"
              style={{ flex: 1 }}
              onKeyDown={e => { if (e.key === 'Enter') saveTpl(); if (e.key === 'Escape') setShowSaveTpl(false); }} />
            <Button variant="ghost" size="sm" onClick={saveTpl}>OK</Button>
          </div>
        ) : (
          <Button variant="ghost" size="sm" onClick={() => setShowSaveTpl(true)}>
            <Bookmark size={11} /> Modèle
          </Button>
        )}
        <Button variant="danger" size="sm" onClick={onDelete}>
          <Trash2 size={12} /> Supprimer
        </Button>
      </div>
    </div>
  );
}

/* ─── Main GanttPad ─── */

export default function GanttPad({ padId, data, onDataChange }: Props) {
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

  const save = useCallback((t: GanttTask[], sc: FieldDef[], tpls: GanttTaskTemplate[]) => {
    const savePadId = padId;
    if (saveTimer.current) clearTimeout(saveTimer.current);
    const d: GanttData = { tasks: t, fieldSchema: sc, taskTemplates: tpls };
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
          if (boardRef.current) void snapshotDomPad(savePadId, boardRef.current);
        }
      } catch (e) {
        if (padIdRef.current === savePadId) setSaveError(e instanceof Error ? e.message : 'Erreur réseau');
      }
      });
    }, SAVE_DEBOUNCE);
  }, [padId, onDataChange]);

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
      if (padIdRef.current === targetPadId) setSaveError(error instanceof Error ? error.message : 'Impossible de vérifier la version serveur');
    }
  };

  const update = (t: GanttTask[], sc = schema, tpls = templates) => { setTasks(t); save(t, sc, tpls); };
  const updateSchema = (sc: FieldDef[]) => { setSchema(sc); save(tasks, sc, templates); };
  const updateTemplates = (tpls: GanttTaskTemplate[]) => { setTemplates(tpls); save(tasks, schema, tpls); };

  const addTask = () => {
    const t: GanttTask = {
      id: uid(), name: 'Nouvelle tâche',
      start: addDays(today(), viewOffset + 7),
      end: addDays(today(), viewOffset + 14),
      progress: 0, priority: 'none', fields: [], attachments: [],
    };
    update([...tasks, t]);
    setSelectedId(t.id);
  };

  const addMilestone = () => {
    const d = addDays(today(), viewOffset + 14);
    const t: GanttTask = {
      id: uid(), name: 'Jalon', start: d, end: d,
      progress: 0, milestone: true, priority: 'none', fields: [], attachments: [],
    };
    update([...tasks, t]);
    setSelectedId(t.id);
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

  return (
    <div className="gantt" ref={boardRef}>
      {conflict && (
        <div role="alert" style={{ background: 'var(--ap-yellow)', color: '#000', padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>
          {draftBaselineUnknown ? '⚠️ Ce brouillon ancien ne contient pas la version serveur de référence.' : '⚠️ Ce planning a été modifié sur un autre appareil.'}
          {' '}<Button variant="danger" size="sm" onClick={overwriteServerWithDraft}>Écraser la version serveur avec ce brouillon</Button>
          <Button variant="ghost" size="sm" onClick={discardDraftAndLoadServer}>Abandonner le brouillon et charger la version serveur</Button>
        </div>
      )}
      {draftRestored && !conflict && <div role="status" style={{ padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>Brouillon local récupéré. <Button size="sm" onClick={() => save(tasks, schema, templates)}>Enregistrer maintenant</Button></div>}
      {saveError && <div role="alert" style={{ padding: 'var(--ap-space-2) var(--ap-space-3)', fontSize: 'var(--ap-text-sm)', textAlign: 'center' }}>⚠️ Échec de sauvegarde ({saveError}). {draftAvailable ? 'Brouillon conservé sur cet appareil.' : 'Échec de la copie locale : garde cette page ouverte et réessaie.'} <Button size="sm" onClick={() => save(tasks, schema, templates)}>Réessayer</Button></div>}
      {/* Toolbar */}
      <div className="gantt__toolbar">
        <div className="gantt__toolbar-left">
          <Button size="sm" onClick={addTask}><Plus size={13} /> Tâche</Button>
          <Button variant="ghost" size="sm" onClick={addMilestone}><Flag size={12} /> Jalon</Button>
          {templates.length > 0 && (
            <div style={{ position: 'relative' }}>
              <Button variant="ghost" size="sm"
                onClick={() => setShowTplMenu(v => !v)}>
                <Bookmark size={12} /> Modèles <ChevronDown size={10} />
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
          <Button variant="ghost" size="sm" onClick={() => setViewOffset(v => v - 30)}>‹‹ -30j</Button>
          <Button variant="ghost" size="sm" onClick={() => setViewOffset(0)}>Aujourd'hui</Button>
          <Button variant="ghost" size="sm" onClick={() => setViewOffset(v => v + 30)}>+30j ››</Button>
        </div>
      </div>

      {/* Main layout */}
      <div className="gantt__body">
        {/* Left: task list */}
        <div className="gantt__labels">
          <div className="gantt__labels-header">Tâches</div>
          {tasks.map(task => (
            <div
              key={task.id}
              className={`gantt__row${selectedId === task.id ? ' gantt__row--selected' : ''}`}
              role="button"
              tabIndex={0}
              aria-label={`Ouvrir les détails de la tâche ${task.name}`}
              aria-pressed={selectedId === task.id}
              onClick={() => setSelectedId(task.id === selectedId ? null : task.id)}
              onKeyDown={event => {
                if (event.key === 'Enter' || event.key === ' ') {
                  event.preventDefault();
                  setSelectedId(task.id === selectedId ? null : task.id);
                }
              }}
            >
              <div className="gantt__row-info">
                {task.milestone && <Flag size={11} className="gantt__milestone-icon" />}
                <span className="gantt__row-name-text">{task.name}</span>
                {task.priority && task.priority !== 'none' && (
                  <span className="gantt__row-priority"
                    style={{ background: PRIORITY_COLORS[task.priority] + '33', color: PRIORITY_COLORS[task.priority] }}>
                    {PRIORITY_LABELS[task.priority]}
                  </span>
                )}
              </div>
              <div className="gantt__row-dates-compact">
                <span>{task.start}</span>
                {!task.milestone && <><span>→</span><span>{task.end}</span></>}
              </div>
            </div>
          ))}
          {tasks.length === 0 && (
            <EmptyState
              title="Aucune tâche"
              description="Créez une première tâche pour commencer le planning."
              action={<Button size="sm" onClick={addTask}><Plus size={13} /> Ajouter une tâche</Button>}
            />
          )}
        </div>

        {/* Center: chart */}
        <div className="gantt__chart-scroll">
          <GanttChart
            tasks={tasks}
            viewStart={viewStart}
            viewDays={viewDays}
            selectedId={selectedId}
            onSelect={id => setSelectedId(id === selectedId ? null : id)}
          />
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
