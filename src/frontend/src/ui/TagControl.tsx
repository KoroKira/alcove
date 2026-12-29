/**
 * Tag control (#491): browse tags with counts, pin favorites, merge or
 * move a tag across the library (preview -> apply -> undo), and
 * explicit creation-time auto-tag rules.
 *
 * Every write goes through the dedicated backend module
 * (application/tag_control.py) via PadWriteService -- this component
 * never touches a pad's tags directly. Merge/move always shows a
 * bounded preview with real counts before the "Apply" button is even
 * enabled, and a successful apply keeps its report + an "Undo" button
 * on screen until the user navigates away or undoes it.
 */
import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X, Star, ArrowRight, Undo2, Plus, Trash2, Filter as FilterIcon } from 'lucide-react';
import { api, ApiError } from '../api/client';
import './TagControl.scss';

interface TagRow {
  tag: string;
  count: number;
  pinned: boolean;
}

interface TagsResponse {
  tags: TagRow[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

interface MergeSampleItem {
  id: string;
  display_name: string;
  tags: string[];
}

interface MergePreview {
  source_tag: string;
  target_tag: string;
  source_count: number;
  target_count: number;
  overlap_count: number;
  resulting_count: number;
  sample: MergeSampleItem[];
  sample_truncated: boolean;
  will_be_capped: boolean;
  apply_cap: number;
}

interface MergeReportItem {
  pad_id: string;
  display_name: string;
  previous_tags: string[];
  new_tags: string[];
  status: 'applied' | 'refused' | 'conflict';
  undo_status: 'restored' | 'conflict' | null;
}

interface MergeReport {
  id: string;
  source_tag: string;
  target_tag: string;
  applied_at: string;
  undone_at: string | null;
  total_matched: number;
  processed_count: number;
  applied_count: number;
  capped: boolean;
  items_truncated: boolean;
  items: MergeReportItem[];
}

type RuleMatchType = 'tag' | 'folder' | 'source_type';

interface Rule {
  id: string;
  match_type: RuleMatchType;
  match_value: string;
  add_tag: string;
  enabled: boolean;
}

interface Props {
  onClose: () => void;
}

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiError && err.message) return err.message;
  return fallback;
}

export default function TagControl({ onClose }: Props) {
  const { t } = useTranslation();
  const [tags, setTags] = useState<TagsResponse | null>(null);
  const [tagsError, setTagsError] = useState('');
  const [tagsLimit, setTagsLimit] = useState(50);

  const [sourceTag, setSourceTag] = useState('');
  const [targetTag, setTargetTag] = useState('');
  const [mergeReason, setMergeReason] = useState('');
  const [preview, setPreview] = useState<MergePreview | null>(null);
  const [report, setReport] = useState<MergeReport | null>(null);
  const [mergeBusy, setMergeBusy] = useState(false);
  const [mergeError, setMergeError] = useState('');

  const [rules, setRules] = useState<Rule[] | null>(null);
  const [rulesError, setRulesError] = useState('');
  const [newRuleType, setNewRuleType] = useState<RuleMatchType>('tag');
  const [newRuleValue, setNewRuleValue] = useState('');
  const [newRuleTag, setNewRuleTag] = useState('');

  const [filterText, setFilterText] = useState('');
  const [filterMode, setFilterMode] = useState<'any' | 'all'>('any');
  const [filterResult, setFilterResult] = useState<{ names: string[]; hasMore: boolean } | null>(null);
  const [filterError, setFilterError] = useState('');

  const loadTags = useCallback((limit: number) => {
    api.get<TagsResponse>(`/api/tag-control/tags?limit=${limit}&offset=0`)
      .then(res => { setTags(res); setTagsError(''); })
      .catch(err => setTagsError(errorMessage(err, t('tagsControl.loadError'))));
  }, [t]);

  useEffect(() => { loadTags(tagsLimit); }, [loadTags, tagsLimit]);

  const loadRules = useCallback(() => {
    api.get<Rule[]>('/api/tag-control/rules')
      .then(res => { setRules(res); setRulesError(''); })
      .catch(err => setRulesError(errorMessage(err, t('tagsControl.loadError'))));
  }, [t]);

  useEffect(() => { loadRules(); }, [loadRules]);

  const togglePin = async (tag: string, pinned: boolean) => {
    try {
      await api.put(`/api/tag-control/tags/${encodeURIComponent(tag)}/favorite`, { body: { pinned } });
      loadTags(tagsLimit);
    } catch (err) {
      setTagsError(errorMessage(err, t('tagsControl.loadError')));
    }
  };

  const runPreview = async () => {
    setMergeError('');
    setReport(null);
    if (!sourceTag.trim() || !targetTag.trim()) return;
    setMergeBusy(true);
    try {
      const result = await api.post<MergePreview>('/api/tag-control/merge/preview', {
        body: { source_tag: sourceTag.trim(), target_tag: targetTag.trim() },
      });
      setPreview(result);
    } catch (err) {
      setPreview(null);
      setMergeError(errorMessage(err, t('tagsControl.errorGeneric')));
    } finally {
      setMergeBusy(false);
    }
  };

  const applyMerge = async () => {
    if (!preview) return;
    setMergeBusy(true);
    setMergeError('');
    try {
      const idempotencyKey = `tag-control-merge-${preview.source_tag}-${preview.target_tag}-${Date.now()}`;
      const result = await api.post<MergeReport>('/api/tag-control/merge/apply', {
        body: {
          source_tag: preview.source_tag, target_tag: preview.target_tag,
          reason: mergeReason.trim() || undefined,
        },
        headers: { 'Idempotency-Key': idempotencyKey },
      });
      setReport(result);
      setPreview(null);
      loadTags(tagsLimit);
    } catch (err) {
      setMergeError(errorMessage(err, t('tagsControl.errorGeneric')));
    } finally {
      setMergeBusy(false);
    }
  };

  const undoMerge = async () => {
    if (!report) return;
    setMergeBusy(true);
    setMergeError('');
    try {
      const result = await api.post<MergeReport>(`/api/tag-control/merge/${report.id}/undo`, {});
      setReport(result);
      loadTags(tagsLimit);
    } catch (err) {
      setMergeError(errorMessage(err, t('tagsControl.errorGeneric')));
    } finally {
      setMergeBusy(false);
    }
  };

  const addRule = async () => {
    if (!newRuleValue.trim() || !newRuleTag.trim()) return;
    try {
      await api.post('/api/tag-control/rules', {
        body: { match_type: newRuleType, match_value: newRuleValue.trim(), add_tag: newRuleTag.trim() },
      });
      setNewRuleValue('');
      setNewRuleTag('');
      loadRules();
    } catch (err) {
      setRulesError(errorMessage(err, t('tagsControl.errorGeneric')));
    }
  };

  const toggleRule = async (rule: Rule) => {
    try {
      await api.patch(`/api/tag-control/rules/${rule.id}`, { body: { enabled: !rule.enabled } });
      loadRules();
    } catch (err) {
      setRulesError(errorMessage(err, t('tagsControl.errorGeneric')));
    }
  };

  const deleteRule = async (rule: Rule) => {
    try {
      await api.delete(`/api/tag-control/rules/${rule.id}`);
      loadRules();
    } catch (err) {
      setRulesError(errorMessage(err, t('tagsControl.errorGeneric')));
    }
  };

  const runFilter = async () => {
    setFilterError('');
    const list = filterText.split(',').map(s => s.trim()).filter(Boolean);
    if (list.length === 0) { setFilterResult(null); return; }
    try {
      const params = new URLSearchParams({
        tags: list.join(','), tags_match: filterMode, limit: '20',
      });
      const result = await api.get<{ items: { display_name: string }[]; has_more: boolean }>(
        `/api/pad/index?${params.toString()}`,
      );
      setFilterResult({ names: result.items.map(i => i.display_name), hasMore: result.has_more });
    } catch (err) {
      setFilterResult(null);
      setFilterError(errorMessage(err, t('tagsControl.errorGeneric')));
    }
  };

  const statusLabel = (status: MergeReportItem['status']) =>
    status === 'applied' ? t('tagsControl.statusApplied')
      : status === 'conflict' ? t('tagsControl.statusConflict')
        : t('tagsControl.statusRefused');

  return (
    <div className="tag-control-overlay" onClick={e => e.target === e.currentTarget && onClose()}>
      <div className="tag-control" role="dialog" aria-modal="true" aria-label={t('tagsControl.title')}>
        <div className="tag-control__header">
          <span className="tag-control__title">{t('tagsControl.title')}</span>
          <button className="tag-control__close" onClick={onClose} aria-label={t('common.close')}><X size={16} /></button>
        </div>
        <p className="tag-control__subtitle">{t('tagsControl.subtitle')}</p>

        {/* Tags with counts + favorites */}
        <section className="tag-control__section">
          <h2>{t('tagsControl.tagsTitle')}</h2>
          {tagsError && <p className="tag-control__error">{tagsError}</p>}
          {!tags && !tagsError && <p className="tag-control__empty">{t('tagsControl.loading')}</p>}
          {tags && tags.tags.length === 0 && <p className="tag-control__empty">{t('tagsControl.empty')}</p>}
          {tags && tags.tags.length > 0 && (
            <ul className="tag-control__tag-list">
              {tags.tags.map(row => (
                <li key={row.tag} className="tag-control__tag-row">
                  <button
                    className={`tag-control__pin${row.pinned ? ' is-pinned' : ''}`}
                    onClick={() => togglePin(row.tag, !row.pinned)}
                    aria-label={row.pinned ? t('tagsControl.unpin', { tag: row.tag }) : t('tagsControl.pin', { tag: row.tag })}
                    title={row.pinned ? t('tagsControl.unpin', { tag: row.tag }) : t('tagsControl.pin', { tag: row.tag })}
                  >
                    <Star size={14} fill={row.pinned ? 'currentColor' : 'none'} />
                  </button>
                  <span className="tag-control__tag-name">#{row.tag}</span>
                  <span className="tag-control__tag-count">
                    {t('tagsControl.count', { count: row.count })}
                  </span>
                </li>
              ))}
            </ul>
          )}
          {tags?.has_more && (
            <button className="tag-control__load-more" onClick={() => setTagsLimit(l => l + 50)}>
              {t('tagsControl.loadMore')}
            </button>
          )}
        </section>

        {/* Merge / move */}
        <section className="tag-control__section">
          <h2>{t('tagsControl.mergeTitle')}</h2>
          <div className="tag-control__merge-form">
            <input
              value={sourceTag} onChange={e => { setSourceTag(e.target.value); setPreview(null); }}
              placeholder={t('tagsControl.mergeSourcePlaceholder')} aria-label={t('tagsControl.mergeSource')}
            />
            <ArrowRight size={16} aria-hidden="true" />
            <input
              value={targetTag} onChange={e => { setTargetTag(e.target.value); setPreview(null); }}
              placeholder={t('tagsControl.mergeTargetPlaceholder')} aria-label={t('tagsControl.mergeTarget')}
            />
            <button onClick={runPreview} disabled={mergeBusy || !sourceTag.trim() || !targetTag.trim()}>
              {t('tagsControl.mergePreview')}
            </button>
          </div>
          <input
            className="tag-control__merge-reason"
            value={mergeReason} onChange={e => setMergeReason(e.target.value)}
            placeholder={t('tagsControl.mergeReason')}
          />
          {mergeError && <p className="tag-control__error">{mergeError}</p>}

          {preview && (
            <div className="tag-control__preview">
              <p>
                {t('tagsControl.mergeSummary', {
                  source: preview.source_count, sourceTag: preview.source_tag,
                  target: preview.target_count, targetTag: preview.target_tag,
                  overlap: preview.overlap_count, resulting: preview.resulting_count,
                })}
              </p>
              {preview.will_be_capped && (
                <p className="tag-control__notice">{t('tagsControl.mergeCapped', { cap: preview.apply_cap })}</p>
              )}
              {preview.sample.length > 0 && (
                <>
                  <h3>{t('tagsControl.mergeSampleTitle')}</h3>
                  <ul className="tag-control__sample-list">
                    {preview.sample.map(item => <li key={item.id}>{item.display_name}</li>)}
                  </ul>
                  {preview.sample_truncated && (
                    <p className="tag-control__truncated">
                      {t('tagsControl.mergeSampleTruncated', { count: preview.source_count - preview.sample.length })}
                    </p>
                  )}
                </>
              )}
              <p className="tag-control__confirm">{t('tagsControl.mergeConfirm', { count: preview.source_count })}</p>
              <div className="tag-control__confirm-actions">
                <button className="tag-control__apply" onClick={applyMerge} disabled={mergeBusy}>
                  {t('tagsControl.mergeApply')}
                </button>
                <button onClick={() => setPreview(null)} disabled={mergeBusy}>{t('tagsControl.mergeCancel')}</button>
              </div>
            </div>
          )}

          {report && (
            <div className="tag-control__report">
              <p>
                {report.undone_at
                  ? t('tagsControl.mergeUndone', { count: report.items.filter(i => i.undo_status === 'restored').length })
                  : t('tagsControl.mergeApplied', { count: report.applied_count })}
              </p>
              {report.undone_at && report.items.some(i => i.undo_status === 'conflict') && (
                <p className="tag-control__notice">
                  {t('tagsControl.mergeUndoConflict', {
                    count: report.items.filter(i => i.undo_status === 'conflict').length,
                  })}
                </p>
              )}
              <ul className="tag-control__report-list">
                {report.items.map(item => (
                  <li key={item.pad_id} className={`tag-control__report-item is-${item.status}`}>
                    <span>{item.display_name}</span>
                    <span className="tag-control__report-status">
                      {item.undo_status === 'restored' ? t('tagsControl.statusApplied')
                        : item.undo_status === 'conflict' ? t('tagsControl.statusConflict')
                          : statusLabel(item.status)}
                    </span>
                  </li>
                ))}
              </ul>
              {!report.undone_at && (
                <button className="tag-control__undo" onClick={undoMerge} disabled={mergeBusy}>
                  <Undo2 size={14} /> {t('tagsControl.mergeUndo')}
                </button>
              )}
            </div>
          )}
        </section>

        {/* Any/all tag filter */}
        <section className="tag-control__section">
          <h2><FilterIcon size={14} /> {t('tagsControl.filterTitle')}</h2>
          <div className="tag-control__filter-form">
            <input
              value={filterText} onChange={e => setFilterText(e.target.value)}
              placeholder={t('tagsControl.filterPlaceholder')} aria-label={t('tagsControl.filterTitle')}
            />
            <select value={filterMode} onChange={e => setFilterMode(e.target.value as 'any' | 'all')}>
              <option value="any">{t('tagsControl.filterModeAny')}</option>
              <option value="all">{t('tagsControl.filterModeAll')}</option>
            </select>
            <button onClick={runFilter} disabled={!filterText.trim()}>{t('tagsControl.mergePreview')}</button>
          </div>
          {filterError && <p className="tag-control__error">{filterError}</p>}
          {filterResult && (
            <>
              <p>{t('tagsControl.filterResult', { count: filterResult.names.length })}</p>
              <ul className="tag-control__sample-list">
                {filterResult.names.map((name, i) => <li key={`${name}-${i}`}>{name}</li>)}
              </ul>
            </>
          )}
        </section>

        {/* Rules CRUD */}
        <section className="tag-control__section">
          <h2>{t('tagsControl.rulesTitle')}</h2>
          <p className="tag-control__hint">{t('tagsControl.rulesDescription')}</p>
          {rulesError && <p className="tag-control__error">{rulesError}</p>}
          {rules && rules.length === 0 && <p className="tag-control__empty">{t('tagsControl.ruleEmpty')}</p>}
          {rules && rules.length > 0 && (
            <ul className="tag-control__rule-list">
              {rules.map(rule => (
                <li key={rule.id} className="tag-control__rule-row">
                  <label className="tag-control__rule-toggle">
                    <input type="checkbox" checked={rule.enabled} onChange={() => toggleRule(rule)} />
                    {t('tagsControl.ruleEnabled')}
                  </label>
                  <span className="tag-control__rule-text">
                    {rule.match_type === 'tag' ? t('tagsControl.ruleIfTag')
                      : rule.match_type === 'folder' ? t('tagsControl.ruleIfFolder')
                        : t('tagsControl.ruleIfSource')}
                    {' '}&quot;{rule.match_value}&quot;{' '}
                    {t('tagsControl.ruleThenAdd')} &quot;{rule.add_tag}&quot;
                  </span>
                  <button className="tag-control__rule-delete" onClick={() => deleteRule(rule)} aria-label={t('tagsControl.ruleDelete')}>
                    <Trash2 size={14} />
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="tag-control__rule-form">
            <select value={newRuleType} onChange={e => setNewRuleType(e.target.value as RuleMatchType)}>
              <option value="tag">{t('tagsControl.ruleIfTag')}</option>
              <option value="folder">{t('tagsControl.ruleIfFolder')}</option>
              <option value="source_type">{t('tagsControl.ruleIfSource')}</option>
            </select>
            <input
              value={newRuleValue} onChange={e => setNewRuleValue(e.target.value)}
              placeholder={t('tagsControl.ruleValuePlaceholder')}
            />
            <span>{t('tagsControl.ruleThenAdd')}</span>
            <input
              value={newRuleTag} onChange={e => setNewRuleTag(e.target.value)}
              placeholder={t('tagsControl.ruleTagPlaceholder')}
            />
            <button onClick={addRule} disabled={!newRuleValue.trim() || !newRuleTag.trim()}>
              <Plus size={14} /> {t('tagsControl.ruleAdd')}
            </button>
          </div>
        </section>
      </div>
    </div>
  );
}
