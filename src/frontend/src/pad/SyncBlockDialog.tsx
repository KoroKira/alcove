/**
 * Synchronized-block dialog (#464): create a reusable source and
 * insert it, insert an existing readable block, or edit a block in
 * place (every host pad then shows the new text on resolve).
 * Matte violet, existing primitives only.
 */
import React, { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { apiFetch } from '../api/client';
import { Button, Dialog, Input } from '../ui/primitives';
import type { ResolvedSyncBlock, SyncBlockSummary } from '../lib/syncBlocks';

interface Props {
  open: boolean;
  /** Block to edit; null = create / insert mode. */
  editId: string | null;
  workspaceId?: string | undefined;
  onClose: () => void;
  onInsert: (blockId: string) => void;
  onSaved: (block: ResolvedSyncBlock) => void;
}

interface Detail extends ResolvedSyncBlock {
  usage_count?: number;
  usages?: { id: string; title: string }[];
}

async function readJson(response: Response): Promise<Record<string, unknown>> {
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = (data as { detail?: unknown })?.detail;
    throw new Error(typeof detail === 'string' ? detail : `HTTP ${response.status}`);
  }
  return data as Record<string, unknown>;
}

const SyncBlockDialog: React.FC<Props> = ({
  open, editId, workspaceId, onClose, onInsert, onSaved,
}) => {
  const { t } = useTranslation();
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [existing, setExisting] = useState<SyncBlockSummary[]>([]);
  const [usageCount, setUsageCount] = useState<number | null>(null);
  const [expectedUpdatedAt, setExpectedUpdatedAt] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setTitle('');
    setContent('');
    setExisting([]);
    setUsageCount(null);
    setExpectedUpdatedAt(null);
    setError(null);
    setLoading(true);
    let cancelled = false;
    const load = editId
      ? apiFetch(`/api/pad/sync-blocks/${editId}`).then(readJson).then(data => {
          if (cancelled) return;
          const detail = data as unknown as Detail;
          setTitle(detail.title ?? '');
          setContent(detail.content ?? '');
          setUsageCount(detail.usage_count ?? null);
          setExpectedUpdatedAt(detail.updated_at ?? null);
        })
      : apiFetch(
          `/api/pad/sync-blocks${workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ''}`,
        ).then(readJson).then(data => {
          if (!cancelled) setExisting((data.blocks as SyncBlockSummary[]) ?? []);
        });
    load
      .catch(() => { if (!cancelled) setError(t('documentPad.syncFailed')); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [open, editId, workspaceId, t]);

  const createAndInsert = async () => {
    setBusy(true);
    setError(null);
    try {
      const data = await readJson(await apiFetch('/api/pad/sync-blocks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: title.trim(), content, workspace_id: workspaceId ?? null }),
      }));
      onInsert(String(data.id));
      onClose();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t('documentPad.syncFailed'));
    } finally {
      setBusy(false);
    }
  };

  const saveEdit = async () => {
    if (!editId) return;
    setBusy(true);
    setError(null);
    try {
      const data = await readJson(await apiFetch(`/api/pad/sync-blocks/${editId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: title.trim(),
          content,
          expected_updated_at: expectedUpdatedAt,
        }),
      }));
      onSaved({ ...(data as unknown as ResolvedSyncBlock), status: 'ok' });
      onClose();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t('documentPad.syncFailed'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={t(editId ? 'documentPad.syncEditTitle' : 'documentPad.syncInsertTitle')}
      description={t('documentPad.syncHint')}
    >
      <div className="sync-block-dialog">
        {error && <div className="document-pad__recovery-error" role="alert">{error}</div>}
        {!editId && (
          <section aria-label={t('documentPad.syncExisting')}>
            <h3 className="sync-block-dialog__heading">{t('documentPad.syncExisting')}</h3>
            {loading ? (
              <p className="sync-block-dialog__muted">{t('documentPad.syncLoading')}</p>
            ) : existing.length === 0 ? (
              <p className="sync-block-dialog__muted">{t('documentPad.syncNoExisting')}</p>
            ) : (
              <ul className="sync-block-dialog__list">
                {existing.map(block => (
                  <li key={block.id}>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="sync-block-dialog__item"
                      onClick={() => { onInsert(block.id); onClose(); }}
                    >
                      <span>{block.title}</span>
                      <span className="sync-block-dialog__insert">{t('documentPad.syncInsert')}</span>
                    </Button>
                  </li>
                ))}
              </ul>
            )}
            <h3 className="sync-block-dialog__heading">{t('documentPad.syncCreate')}</h3>
          </section>
        )}
        {editId && usageCount !== null && (
          <p className="sync-block-dialog__muted">
            {t('documentPad.syncUsages', { count: usageCount })}
          </p>
        )}
        <Input
          label={t('documentPad.syncTitleLabel')}
          value={title}
          onChange={e => setTitle(e.target.value)}
          maxLength={100}
          autoFocus={!editId}
        />
        <label className="sync-block-dialog__content-label">
          <span>{t('documentPad.syncContentLabel')}</span>
          <textarea
            className="sync-block-dialog__content"
            value={content}
            onChange={e => setContent(e.target.value)}
            placeholder={t('documentPad.syncContentPlaceholder')}
            rows={8}
          />
        </label>
        <div className="document-pad__dialog-actions">
          <Button variant="ghost" onClick={onClose}>{t('documentPad.cancel')}</Button>
          {editId ? (
            <Button loading={busy} disabled={!title.trim() || loading} onClick={() => void saveEdit()}>
              {t('documentPad.save')}
            </Button>
          ) : (
            <Button loading={busy} disabled={!title.trim()} onClick={() => void createAndInsert()}>
              {t('documentPad.syncCreateAndInsert')}
            </Button>
          )}
        </div>
      </div>
    </Dialog>
  );
};

export default SyncBlockDialog;
