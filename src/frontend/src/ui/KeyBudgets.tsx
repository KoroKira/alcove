import React, { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import './KeyBudgets.scss';

/**
 * Per-key daily budgets (#262), shared by Settings > MCP connections
 * and Settings > API tokens. A ceiling is optional: empty = unlimited
 * (the default for every key). The gauge shows today's UTC counters
 * the backend returns; >= 80 % warns, 100 % means refused until the
 * next UTC day.
 */
export interface KeyBudgetUsage {
  daily_call_limit?: number | null;
  daily_write_limit?: number | null;
  daily_pad_limit?: number | null;
  calls_today?: number;
  writes_today?: number;
  pads_today?: number;
}

export interface KeyBudgetValues {
  daily_call_limit: number | null;
  daily_write_limit: number | null;
  daily_pad_limit: number | null;
}

export type KeyBudgetInputs = Record<keyof KeyBudgetValues, string>;

export const EMPTY_BUDGET_INPUTS: KeyBudgetInputs = {
  daily_call_limit: '',
  daily_write_limit: '',
  daily_pad_limit: '',
};

const DIMENSIONS = [
  { field: 'daily_call_limit', counter: 'calls_today', labelKey: 'keyBudgets.calls', shortKey: 'keyBudgets.callsShort' },
  { field: 'daily_write_limit', counter: 'writes_today', labelKey: 'keyBudgets.writes', shortKey: 'keyBudgets.writesShort' },
  { field: 'daily_pad_limit', counter: 'pads_today', labelKey: 'keyBudgets.pads', shortKey: 'keyBudgets.padsShort' },
] as const;

/** '' -> null (unlimited), digits >= 1 -> number, anything else invalid. */
export function parseBudgetInputs(inputs: KeyBudgetInputs): KeyBudgetValues | null {
  const values = {} as KeyBudgetValues;
  for (const { field } of DIMENSIONS) {
    const raw = inputs[field].trim();
    if (!raw) {
      values[field] = null;
      continue;
    }
    if (!/^\d+$/.test(raw)) return null;
    const parsed = Number(raw);
    if (!Number.isSafeInteger(parsed) || parsed < 1 || parsed > 1_000_000) return null;
    values[field] = parsed;
  }
  return values;
}

/** Create payloads omit unlimited ceilings; PATCH sends explicit nulls. */
export function setBudgetValues(values: KeyBudgetValues): Partial<KeyBudgetValues> {
  return Object.fromEntries(
    Object.entries(values).filter(([, value]) => value !== null),
  ) as Partial<KeyBudgetValues>;
}

export function inputsFromUsage(usage: KeyBudgetUsage): KeyBudgetInputs {
  return {
    daily_call_limit: usage.daily_call_limit ? String(usage.daily_call_limit) : '',
    daily_write_limit: usage.daily_write_limit ? String(usage.daily_write_limit) : '',
    daily_pad_limit: usage.daily_pad_limit ? String(usage.daily_pad_limit) : '',
  };
}

export function KeyBudgetFields({
  idPrefix,
  inputs,
  onChange,
  disabled,
}: {
  idPrefix: string;
  inputs: KeyBudgetInputs;
  onChange: (inputs: KeyBudgetInputs) => void;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <fieldset className="key-budgets__fields" disabled={disabled}>
      <legend>{t('keyBudgets.legend')}</legend>
      <p className="key-budgets__hint">{t('keyBudgets.hint')}</p>
      <div className="key-budgets__grid">
        {DIMENSIONS.map(({ field, labelKey }) => (
          <div key={field} className="key-budgets__field">
            <label htmlFor={`${idPrefix}-${field}`}>{t(labelKey)}</label>
            <input
              id={`${idPrefix}-${field}`}
              type="number"
              inputMode="numeric"
              min={1}
              max={1_000_000}
              step={1}
              value={inputs[field]}
              placeholder={t('keyBudgets.unlimited')}
              onChange={event => onChange({ ...inputs, [field]: event.target.value })}
            />
          </div>
        ))}
      </div>
    </fieldset>
  );
}

export function KeyBudgetGauge({ usage }: { usage: KeyBudgetUsage }) {
  const { t } = useTranslation();
  return (
    <div className="key-budgets__gauge">
      {DIMENSIONS.map(({ field, counter, shortKey }) => {
        const limit = usage[field] ?? null;
        const used = usage[counter] ?? 0;
        const ratio = limit ? Math.min(1, used / limit) : 0;
        const state = limit && used >= limit ? 'full' : limit && ratio >= 0.8 ? 'warn' : 'ok';
        return (
          <div key={field} className="key-budgets__row">
            <span className="key-budgets__label">{t(shortKey)}</span>
            {limit ? (
              <>
                <span
                  className={`key-budgets__bar key-budgets__bar--${state}`}
                  role="progressbar"
                  aria-label={t(shortKey)}
                  aria-valuemin={0}
                  aria-valuemax={limit}
                  aria-valuenow={Math.min(used, limit)}
                >
                  <span style={{ width: `${Math.round(ratio * 100)}%` }} />
                </span>
                <span className="key-budgets__count">
                  {t('keyBudgets.usage', { used, limit })}
                  {state === 'warn' && <> · {t('keyBudgets.nearLimit')}</>}
                  {state === 'full' && <> · {t('keyBudgets.reached')}</>}
                </span>
              </>
            ) : (
              <span className="key-budgets__count">
                {t('keyBudgets.usageUnlimited', { used })}
              </span>
            )}
          </div>
        );
      })}
    </div>
  );
}

export function KeyBudgetEditor({
  usage,
  disabled,
  onSave,
}: {
  usage: KeyBudgetUsage;
  disabled?: boolean;
  onSave: (values: KeyBudgetValues) => Promise<void>;
}) {
  const { t } = useTranslation();
  const id = useId();
  const [open, setOpen] = useState(false);
  const [inputs, setInputs] = useState<KeyBudgetInputs>(EMPTY_BUDGET_INPUTS);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  if (!open) {
    return (
      <button
        type="button"
        className="key-budgets__edit"
        disabled={disabled}
        onClick={() => {
          setInputs(inputsFromUsage(usage));
          setError('');
          setOpen(true);
        }}
      >
        {t('keyBudgets.edit')}
      </button>
    );
  }

  const save = async () => {
    const values = parseBudgetInputs(inputs);
    if (!values) {
      setError(t('keyBudgets.invalid'));
      return;
    }
    setBusy(true);
    setError('');
    try {
      await onSave(values);
      setOpen(false);
    } catch (cause) {
      setError(cause instanceof Error && cause.message ? cause.message : t('keyBudgets.saveFailed'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="key-budgets__editor">
      <KeyBudgetFields idPrefix={id} inputs={inputs} onChange={setInputs} disabled={busy} />
      {error && <p role="alert">{error}</p>}
      <div className="key-budgets__actions">
        <button type="button" disabled={busy} onClick={() => void save()}>
          {t('keyBudgets.save')}
        </button>
        <button type="button" disabled={busy} onClick={() => setOpen(false)}>
          {t('sidebar.bulkCancel')}
        </button>
      </div>
    </div>
  );
}
