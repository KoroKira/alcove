import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import {
  KeyBudgetEditor, KeyBudgetGauge, parseBudgetInputs, setBudgetValues,
} from './KeyBudgets';

describe('parseBudgetInputs', () => {
  it('empty means unlimited, digits set ceilings', () => {
    expect(parseBudgetInputs({
      daily_call_limit: '', daily_write_limit: ' 50 ', daily_pad_limit: '3',
    })).toEqual({
      daily_call_limit: null, daily_write_limit: 50, daily_pad_limit: 3,
    });
  });

  it('rejects zero, decimals and junk', () => {
    for (const bad of ['0', '-1', '1.5', 'abc', '1000001']) {
      expect(parseBudgetInputs({
        daily_call_limit: bad, daily_write_limit: '', daily_pad_limit: '',
      })).toBeNull();
    }
  });

  it('create payloads omit unlimited ceilings', () => {
    expect(setBudgetValues({
      daily_call_limit: 10, daily_write_limit: null, daily_pad_limit: null,
    })).toEqual({ daily_call_limit: 10 });
  });
});

describe('KeyBudgetGauge', () => {
  it('shows counters, warn and full states, unlimited without a bar', () => {
    render(<KeyBudgetGauge usage={{
      daily_call_limit: 100, calls_today: 85,
      daily_write_limit: 10, writes_today: 10,
      daily_pad_limit: null, pads_today: 4,
    }} />);
    const bars = screen.getAllByRole('progressbar');
    expect(bars).toHaveLength(2);
    expect(bars[0]).toHaveAttribute('aria-valuenow', '85');
    expect(bars[0]).toHaveClass('key-budgets__bar--warn');
    expect(bars[1]).toHaveClass('key-budgets__bar--full');
    expect(screen.getByText(/keyBudgets\.nearLimit/)).toBeInTheDocument();
    expect(screen.getByText(/keyBudgets\.reached/)).toBeInTheDocument();
    expect(screen.getByText(/keyBudgets\.usageUnlimited/)).toBeInTheDocument();
  });
});

describe('KeyBudgetEditor', () => {
  it('saves edited ceilings with explicit null for cleared fields', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<KeyBudgetEditor
      usage={{ daily_call_limit: 100, daily_write_limit: 20, daily_pad_limit: null }}
      onSave={onSave}
    />);
    fireEvent.click(screen.getByRole('button', { name: 'keyBudgets.edit' }));
    const calls = screen.getByLabelText('keyBudgets.calls') as HTMLInputElement;
    const writes = screen.getByLabelText('keyBudgets.writes') as HTMLInputElement;
    expect(calls.value).toBe('100');
    fireEvent.change(calls, { target: { value: '250' } });
    fireEvent.change(writes, { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'keyBudgets.save' }));
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({
      daily_call_limit: 250, daily_write_limit: null, daily_pad_limit: null,
    }));
    expect(screen.getByRole('button', { name: 'keyBudgets.edit' })).toBeInTheDocument();
  });

  it('refuses invalid input without calling onSave', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<KeyBudgetEditor usage={{}} onSave={onSave} />);
    fireEvent.click(screen.getByRole('button', { name: 'keyBudgets.edit' }));
    fireEvent.change(screen.getByLabelText('keyBudgets.calls'), { target: { value: '0' } });
    fireEvent.click(screen.getByRole('button', { name: 'keyBudgets.save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('keyBudgets.invalid');
    expect(onSave).not.toHaveBeenCalled();
  });
});
