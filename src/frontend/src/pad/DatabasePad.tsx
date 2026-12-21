import React, { useState, useEffect, useRef, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { Plus, Trash2, Table2, Columns3, X } from 'lucide-react';
import { snapshotDomPad } from '../lib/thumbnailSnapshot';
import { enqueueSerializedSave } from '../lib/saveQueue';
import { retryStructuredSaveAfterMetadataChange } from '../lib/metadataConflict';
import { useRetryOnReconnect } from '../hooks/useRetryOnReconnect';
import { advanceStructuredPadDraftVersion, clearStructuredPadDraft, fetchAndSnapshotStructuredPadVersion, hasStructuredPadDraft, isStructuredPadDraftStale, readStructuredPadDraftRecord, removeStructuredPadDraft, UNKNOWN_STRUCTURED_DRAFT_BASELINE, writeStructuredPadDraft } from '../lib/structuredPadDraft';
import { Badge, Button, EmptyState, IconButton, Input, useConfirm } from '../ui/primitives';
import './DatabasePad.scss';
import { apiFetch } from '../api/client';

export interface DbColumn { id: string; name: string; }
export interface DbRow { id: string; cells: Record<string, string>; }
export interface DatabaseData { columns: DbColumn[]; rows: DbRow[]; groupBy?: string | undefined; updated_at?: string | undefined; }

interface Props {
  padId: string;
  data: DatabaseData;
  onDataChange: (d: DatabaseData) => void;
}

const uid = (p: string) => `${p}-${Math.random().toString(36).slice(2, 8)}`;

export default function DatabasePad({ padId, data, onDataChange }: Props) {
  const { t } = useTranslation();
  const confirm = useConfirm();
  const padIdRef = useRef(padId);
  padIdRef.current = padId;
  const [view, setView] = useState<'table' | 'board'>('table');
  const [initialDraft] = useState(() => readStructuredPadDraftRecord<DatabaseData>(padId));
  const [local, setLocal] = useState<DatabaseData>(() => initialDraft?.data ?? data);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const saveQueue = useRef<Promise<void>>(Promise.resolve());
  const baselineUnknown = Boolean(initialDraft && (!initialDraft.baselineKnown || !initialDraft.expectedUpdatedAt));
  const initialConflict = Boolean(initialDraft && isStructuredPadDraftStale(initialDraft, data.updated_at ?? null));
  const baselineUnknownRef = useRef(baselineUnknown);
  const lastUpdatedAt = useRef<string | null>(initialDraft ? (initialDraft.baselineKnown ? initialDraft.expectedUpdatedAt : UNKNOWN_STRUCTURED_DRAFT_BASELINE) : (data.updated_at ?? null));
  const persistedData = useRef<DatabaseData>(data);
  const allowMetadataRetry = useRef(!initialDraft);
  const [conflict, setConflict] = useState(initialConflict);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [draftRestored, setDraftRestored] = useState(() => hasStructuredPadDraft(padId));
  const [draftBaselineUnknown, setDraftBaselineUnknown] = useState(baselineUnknown);
  const [draftAvailable, setDraftAvailable] = useState(true);
  const boardRef = useRef<HTMLDivElement | null>(null);
  // Keyboard grid navigation (#33): one input per cell, so arrows/Enter
  // move between cells instead of forcing a Tab through every delete
  // button. Refs keyed by row/column id survive re-renders and row adds.
  const cellRefs = useRef(new Map<string, HTMLInputElement>());
  const headRefs = useRef(new Map<string, HTMLInputElement>());
  // Value at focus time, so Escape can cancel the edit in progress
  // (cells otherwise commit on every keystroke).
  const editSnapshot = useRef<{ key: string; value: string } | null>(null);
  // Fresh-state access for async delete handlers: after the confirm dialog
  // resolves, `local` from the click-time closure may be stale.
  const localRef = useRef(local);
  localRef.current = local;
  // One-step undo for column/row deletion: snapshot taken just before the
  // delete commit. Any other mutation clears it (the snapshot would no
  // longer describe the state the user is looking at), as does a timeout.
  const [undoDelete, setUndoDelete] = useState<{ snapshot: DatabaseData; label: string } | null>(null);
  const undoTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const clearUndoDelete = useCallback(() => {
    if (undoTimer.current) clearTimeout(undoTimer.current);
    undoTimer.current = null;
    setUndoDelete(null);
  }, []);
  const offerUndoDelete = useCallback((snapshot: DatabaseData, label: string) => {
    if (undoTimer.current) clearTimeout(undoTimer.current);
    setUndoDelete({ snapshot, label });
    undoTimer.current = setTimeout(() => setUndoDelete(null), 12000);
  }, []);

  // Reset local state when switching to a different database pad.
  useEffect(() => {
    const draft = readStructuredPadDraftRecord<DatabaseData>(padId);
    persistedData.current = data;
    allowMetadataRetry.current = !draft;
    const restored = draft?.data ?? data;
    setLocal(restored);
    const isBaselineUnknown = Boolean(draft && (!draft.baselineKnown || !draft.expectedUpdatedAt));
    baselineUnknownRef.current = isBaselineUnknown;
    lastUpdatedAt.current = draft ? (draft.baselineKnown ? draft.expectedUpdatedAt : UNKNOWN_STRUCTURED_DRAFT_BASELINE) : (data.updated_at ?? null);
    setConflict(Boolean(draft && isStructuredPadDraftStale(draft, data.updated_at ?? null)));
    setSaveError(null);
    setDraftRestored(hasStructuredPadDraft(padId));
    setDraftBaselineUnknown(isBaselineUnknown);
    clearUndoDelete();
    if (saveTimer.current) clearTimeout(saveTimer.current);
    /* eslint-disable-next-line */
  }, [padId]);

  const commit = useCallback((next: DatabaseData, options?: { keepUndo?: boolean }) => {
    if (!options?.keepUndo) clearUndoDelete();
    const savePadId = padId;
    setLocal(next);
    onDataChange(next);
    setDraftAvailable(writeStructuredPadDraft(padId, next, lastUpdatedAt.current, !baselineUnknownRef.current));
    setSaveError(null);
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => {
      void enqueueSerializedSave(saveQueue, async () => {
      if (padIdRef.current !== savePadId) return;
      const expectedUpdatedAt = lastUpdatedAt.current;
      // Strip updated_at from the payload — it's the concurrency baseline,
      // not part of pad.data. Sending it inside `data` would poison the DB.
      const { updated_at: _u, ...payload } = next;
      try {
        let res = await apiFetch(`/api/pad/${savePadId}/data`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ data: payload, expected_updated_at: expectedUpdatedAt }),
        });
        if (res.status === 409 && padIdRef.current === savePadId && allowMetadataRetry.current) {
          res = await retryStructuredSaveAfterMetadataChange(savePadId, persistedData.current, payload, apiFetch) ?? res;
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
            advanceStructuredPadDraftVersion(savePadId, next, j.updated_at);
          }
          clearStructuredPadDraft(savePadId, next);
          if (padIdRef.current !== savePadId) return;
          persistedData.current = next;
          allowMetadataRetry.current = true;
          setConflict(false);
          setSaveError(null);
          setDraftRestored(false);
          baselineUnknownRef.current = false;
          setDraftBaselineUnknown(false);
          if (boardRef.current) void snapshotDomPad(savePadId, boardRef.current);
        }
      } catch (error) {
        if (padIdRef.current === savePadId) setSaveError(error instanceof Error ? error.message : t('database.networkError'));
      }
      });
    }, 400);
  }, [padId, onDataChange, clearUndoDelete]);

  useRetryOnReconnect(Boolean(saveError) && !conflict, () => commit(local));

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
      commit(local);
    } catch (error) {
      if (padIdRef.current === targetPadId) setSaveError(error instanceof Error ? error.message : t('database.verifyServerError'));
    }
  };

  /* ── mutations ── */
  const setCell = (rowId: string, colId: string, value: string) =>
    commit({ ...local, rows: local.rows.map(r => r.id === rowId ? { ...r, cells: { ...r.cells, [colId]: value } } : r) });
  const renameCol = (colId: string, name: string) =>
    commit({ ...local, columns: local.columns.map(c => c.id === colId ? { ...c, name } : c) });
  const addColumn = () => {
    const id = uid('c');
    commit({
      ...local,
      columns: [...local.columns, { id, name: t('database.defaultColumn') }],
      rows: local.rows.map(r => ({ ...r, cells: { ...r.cells, [id]: '' } })),
    });
  };
  const deleteColumn = async (colId: string) => {
    const current = localRef.current;
    const column = current.columns.find(c => c.id === colId);
    if (!column || current.columns.length <= 1) return;
    const name = column.name.trim() || t('database.defaultColumn');
    const filled = current.rows.filter(r => (r.cells[colId] ?? '').trim() !== '').length;
    const confirmed = await confirm({
      title: t('database.deleteColumnTitle', { name }),
      message: filled === 0
        ? t('database.deleteColumnMessageEmpty')
        : t('database.deleteColumnMessage', { count: filled }),
      confirmLabel: t('database.deleteColumn'),
      danger: true,
    });
    if (!confirmed) return;
    const fresh = localRef.current;
    if (fresh.columns.length <= 1 || !fresh.columns.some(c => c.id === colId)) return;
    const columns = fresh.columns.filter(c => c.id !== colId);
    commit({
      ...fresh,
      columns,
      groupBy: fresh.groupBy === colId ? columns[0]?.id : fresh.groupBy,
      rows: fresh.rows.map(r => { const { [colId]: _drop, ...rest } = r.cells; return { ...r, cells: rest }; }),
    }, { keepUndo: true });
    offerUndoDelete(fresh, t('database.columnDeleted', { name }));
  };
  const addRow = () => {
    const cells: Record<string, string> = {};
    local.columns.forEach(c => { cells[c.id] = ''; });
    commit({ ...local, rows: [...local.rows, { id: uid('r'), cells }] });
  };
  const deleteRow = async (rowId: string) => {
    const current = localRef.current;
    const row = current.rows.find(r => r.id === rowId);
    if (!row) return;
    const titleColId = current.columns[0]?.id;
    const name = (titleColId ? row.cells[titleColId] ?? '' : '').trim() || t('database.untitled');
    const filled = current.columns.filter(c => (row.cells[c.id] ?? '').trim() !== '').length;
    const confirmed = await confirm({
      title: t('database.deleteRowTitle', { name }),
      message: filled === 0
        ? t('database.deleteRowMessageEmpty')
        : t('database.deleteRowMessage', { count: filled }),
      confirmLabel: t('database.deleteRow'),
      danger: true,
    });
    if (!confirmed) return;
    const fresh = localRef.current;
    if (!fresh.rows.some(r => r.id === rowId)) return;
    commit({ ...fresh, rows: fresh.rows.filter(r => r.id !== rowId) }, { keepUndo: true });
    offerUndoDelete(fresh, t('database.rowDeleted', { name }));
  };

  const undoLastDelete = () => {
    if (!undoDelete) return;
    const { snapshot } = undoDelete;
    clearUndoDelete();
    commit(snapshot);
  };
  const setGroupBy = (colId: string) => commit({ ...local, groupBy: colId });

  /* ── keyboard grid navigation (#33) ──
     ArrowUp/Down and Enter move between rows (single-line inputs: no
     text is lost, the caret offset is preserved). ArrowLeft/Right only
     leave the cell at the text edge, so cursor editing is untouched.
     Escape cancels the edit in progress, then blurs on a second press. */
  const focusGridInput = (el: HTMLInputElement | undefined, caret: number | 'start' | 'end') => {
    if (!el) return false;
    el.focus();
    const pos = caret === 'start' ? 0 : caret === 'end' ? el.value.length : Math.min(caret, el.value.length);
    try { el.setSelectionRange(pos, pos); } catch { /* non-text input */ }
    return true;
  };
  const focusCellAt = (rowIdx: number, colIdx: number, caret: number | 'start' | 'end') => {
    const row = local.rows[rowIdx];
    const col = local.columns[colIdx];
    if (!row || !col) return false;
    return focusGridInput(cellRefs.current.get(`${row.id}:${col.id}`), caret);
  };
  const focusHeadAt = (colIdx: number, caret: number | 'start' | 'end') => {
    const col = local.columns[colIdx];
    if (!col) return false;
    return focusGridInput(headRefs.current.get(col.id), caret);
  };
  const rememberEdit = (key: string, value: string) => {
    if (editSnapshot.current?.key !== key) editSnapshot.current = { key, value };
  };
  const cancelEdit = (e: React.KeyboardEvent<HTMLInputElement>, key: string, restore: (v: string) => void) => {
    e.preventDefault();
    e.stopPropagation();
    const snap = editSnapshot.current;
    if (snap && snap.key === key && snap.value !== e.currentTarget.value) {
      restore(snap.value);
    } else {
      editSnapshot.current = null;
      e.currentTarget.blur();
    }
  };
  const onCellKeyDown = (e: React.KeyboardEvent<HTMLInputElement>, rowIdx: number, colIdx: number) => {
    if (e.nativeEvent.isComposing) return;
    const input = e.currentTarget;
    const caret = input.selectionStart ?? 0;
    const noSelection = input.selectionStart === input.selectionEnd;
    if ((e.metaKey || e.ctrlKey) && e.key === 'Home') {
      e.preventDefault(); focusCellAt(0, 0, 'start');
    } else if ((e.metaKey || e.ctrlKey) && e.key === 'End') {
      e.preventDefault(); focusCellAt(local.rows.length - 1, local.columns.length - 1, 'end');
    } else if (e.key === 'ArrowDown' || (e.key === 'Enter' && !e.shiftKey)) {
      if (rowIdx < local.rows.length - 1) { e.preventDefault(); focusCellAt(rowIdx + 1, colIdx, caret); }
      else if (e.key === 'Enter') e.preventDefault();
    } else if (e.key === 'ArrowUp' || (e.key === 'Enter' && e.shiftKey)) {
      e.preventDefault();
      if (rowIdx > 0) focusCellAt(rowIdx - 1, colIdx, caret);
      else focusHeadAt(colIdx, caret);
    } else if (e.key === 'ArrowRight' && noSelection && caret === input.value.length && colIdx < local.columns.length - 1) {
      e.preventDefault(); focusCellAt(rowIdx, colIdx + 1, 'start');
    } else if (e.key === 'ArrowLeft' && noSelection && caret === 0 && colIdx > 0) {
      e.preventDefault(); focusCellAt(rowIdx, colIdx - 1, 'end');
    } else if (e.key === 'Escape') {
      const row = local.rows[rowIdx]; const col = local.columns[colIdx];
      if (row && col) cancelEdit(e, `cell:${row.id}:${col.id}`, v => setCell(row.id, col.id, v));
    }
  };
  const onHeadKeyDown = (e: React.KeyboardEvent<HTMLInputElement>, colIdx: number) => {
    if (e.nativeEvent.isComposing) return;
    const input = e.currentTarget;
    const caret = input.selectionStart ?? 0;
    const noSelection = input.selectionStart === input.selectionEnd;
    if (e.key === 'ArrowDown' || e.key === 'Enter') {
      e.preventDefault(); focusCellAt(0, colIdx, caret);
    } else if (e.key === 'ArrowRight' && noSelection && caret === input.value.length && colIdx < local.columns.length - 1) {
      e.preventDefault(); focusHeadAt(colIdx + 1, 'start');
    } else if (e.key === 'ArrowLeft' && noSelection && caret === 0 && colIdx > 0) {
      e.preventDefault(); focusHeadAt(colIdx - 1, 'end');
    } else if (e.key === 'Escape') {
      const col = local.columns[colIdx];
      if (col) cancelEdit(e, `head:${col.id}`, v => renameCol(col.id, v));
    }
  };

  const groupCol = local.groupBy && local.columns.find(c => c.id === local.groupBy)
    ? local.groupBy : local.columns[0]?.id;

  // Distinct group values (in first-seen order), with an explicit empty bucket.
  const groups = (() => {
    const seen: string[] = [];
    local.rows.forEach(r => {
      const v = (r.cells[groupCol!] || '').trim();
      if (!seen.includes(v)) seen.push(v);
    });
    if (!seen.includes('')) seen.push('');
    return seen;
  })();

  const titleCol = local.columns[0]?.id;

  return (
    <div className="dbpad" ref={boardRef}>
      {conflict && (
        <div role="alert" className="dbpad__banner dbpad__banner--warning">
          <span>{draftBaselineUnknown ? t('database.conflictUnknownBaseline') : t('database.conflictModified')}</span>
          <Button variant="danger" size="sm" onClick={overwriteServerWithDraft}>{t('database.overwriteServer')}</Button>
          <Button variant="ghost" size="sm" onClick={discardDraftAndLoadServer}>{t('database.discardDraft')}</Button>
        </div>
      )}
      {draftRestored && !conflict && <div role="status" className="dbpad__banner">{t('database.draftRecovered')} <Button size="sm" onClick={() => commit(local)}>{t('database.saveNow')}</Button></div>}
      {saveError && <div role="alert" className="dbpad__banner dbpad__banner--error">{t('database.saveFailed', { error: saveError })} {draftAvailable ? t('database.draftKept') : t('database.draftCopyFailed')} <Button size="sm" onClick={() => commit(local)}>{t('database.retry')}</Button></div>}
      {undoDelete && (
        <div role="status" className="dbpad__banner dbpad__banner--undo">
          <span>{undoDelete.label}</span>
          <Button size="sm" onClick={undoLastDelete}>{t('database.undoDelete')}</Button>
          <IconButton label={t('common.close')} size="sm" onClick={clearUndoDelete}><X size={12} /></IconButton>
        </div>
      )}
      <div className="dbpad__toolbar">
        <div className="dbpad__views">
          <Button variant={view === 'table' ? 'primary' : 'ghost'} size="sm" className={`dbpad__view-btn${view === 'table' ? ' active' : ''}`} aria-pressed={view === 'table'} onClick={() => setView('table')}>
            <Table2 size={13} /> {t('database.tableView')}
          </Button>
          <Button variant={view === 'board' ? 'primary' : 'ghost'} size="sm" className={`dbpad__view-btn${view === 'board' ? ' active' : ''}`} aria-pressed={view === 'board'} onClick={() => setView('board')}>
            <Columns3 size={13} /> {t('database.boardView')}
          </Button>
        </div>
        {view === 'board' && (
          <label className="dbpad__groupby">
            {t('database.groupBy')}
            <select value={groupCol} onChange={e => setGroupBy(e.target.value)}>
              {local.columns.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </label>
        )}
        {view === 'table' && local.rows.length > 0 && (
          <span className="dbpad__kbd-hint">{t('database.keyboardHint')}</span>
        )}
        <div className="dbpad__spacer" />
        <Button size="sm" className="dbpad__add" onClick={addRow}><Plus size={13} /> {t('database.addRow')}</Button>
      </div>

      {view === 'table' ? (
        <div className="dbpad__table-wrap">
          <table className="dbpad__table">
            <thead>
              <tr>
                <th className="dbpad__th-num">#</th>
                {local.columns.map((col, colIdx) => (
                  <th key={col.id}>
                    <div className="dbpad__col-head">
                      <Input
                        ref={el => { if (el) headRefs.current.set(col.id, el); else headRefs.current.delete(col.id); }}
                        className="dbpad__col-name"
                        aria-label={t('database.columnName')}
                        value={col.name}
                        onChange={e => renameCol(col.id, e.target.value)}
                        onFocus={e => rememberEdit(`head:${col.id}`, e.currentTarget.value)}
                        onKeyDown={e => onHeadKeyDown(e, colIdx)}
                      />
                      {local.columns.length > 1 && (
                        <IconButton label={t('database.deleteColumn')} size="sm" className="dbpad__col-del" onClick={() => void deleteColumn(col.id)}>
                          <X size={11} />
                        </IconButton>
                      )}
                    </div>
                  </th>
                ))}
                <th className="dbpad__th-add">
                  <IconButton label={t('database.addColumn')} size="sm" className="dbpad__add-col" onClick={addColumn}><Plus size={13} /></IconButton>
                </th>
              </tr>
            </thead>
            <tbody>
              {local.rows.map((row, i) => (
                <tr key={row.id}>
                  <td className="dbpad__td-num">
                    <span>{i + 1}</span>
                    <IconButton label={t('database.deleteRow')} size="sm" className="dbpad__row-del" onClick={() => void deleteRow(row.id)}>
                      <Trash2 size={12} />
                    </IconButton>
                  </td>
                  {local.columns.map((col, colIdx) => (
                    <td key={col.id}>
                      <Input
                        ref={el => { const k = `${row.id}:${col.id}`; if (el) cellRefs.current.set(k, el); else cellRefs.current.delete(k); }}
                        className="dbpad__cell"
                        aria-label={t('database.cellLabel', { column: col.name, row: i + 1 })}
                        value={row.cells[col.id] ?? ''}
                        onChange={e => setCell(row.id, col.id, e.target.value)}
                        onFocus={e => rememberEdit(`cell:${row.id}:${col.id}`, e.currentTarget.value)}
                        onKeyDown={e => onCellKeyDown(e, i, colIdx)}
                      />
                    </td>
                  ))}
                  <td />
                </tr>
              ))}
            </tbody>
          </table>
          {local.rows.length === 0 ? (
            <EmptyState
              icon={<Table2 aria-hidden="true" />}
              title={t('database.emptyTitle')}
              description={t('database.emptyDescription')}
              action={<Button size="sm" onClick={addRow}><Plus size={14} /> {t('database.newRow')}</Button>}
            />
          ) : (
            <Button variant="ghost" size="sm" className="dbpad__add-row" onClick={addRow}><Plus size={14} /> {t('database.newRow')}</Button>
          )}
        </div>
      ) : (
        <div className="dbpad__board">
          {groups.map(g => {
            const rows = local.rows.filter(r => (r.cells[groupCol!] || '').trim() === g);
            return (
              <div key={g || '__empty'} className="dbpad__board-col">
                <div className="dbpad__board-col-head">
                  {g || <span className="dbpad__board-empty-label">{t('database.noValue')}</span>}
                  <Badge className="dbpad__board-count">{rows.length}</Badge>
                </div>
                <div className="dbpad__board-cards">
                  {rows.map(row => (
                    <div key={row.id} className="dbpad__card">
                      <div className="dbpad__card-title">{row.cells[titleCol!] || <em>{t('database.untitled')}</em>}</div>
                      {local.columns.filter(c => c.id !== titleCol && c.id !== groupCol).map(c => (
                        row.cells[c.id] ? (
                          <div key={c.id} className="dbpad__card-field">
                            <span className="dbpad__card-field-label">{c.name}</span> {row.cells[c.id]}
                          </div>
                        ) : null
                      ))}
                      <select
                        className="dbpad__card-move"
                        aria-label={t('database.moveCard')}
                        value={g}
                        onChange={e => setCell(row.id, groupCol!, e.target.value)}
                      >
                        {groups.map(gv => <option key={gv || '__e'} value={gv}>{gv || t('database.noValue')}</option>)}
                      </select>
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
