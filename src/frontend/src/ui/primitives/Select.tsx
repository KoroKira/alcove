import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown } from 'lucide-react';
import './primitives.scss';

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface SelectProps {
  options: SelectOption[];
  value: string;
  onChange: (value: string) => void;
  label?: string;
  placeholder?: string;
  disabled?: boolean;
  id?: string;
  size?: 'sm' | 'md';
  className?: string;
  'aria-label'?: string;
}

const normalize = (value: string) =>
  value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase();

export function Select({
  options,
  value,
  onChange,
  label,
  placeholder,
  disabled = false,
  id,
  size = 'md',
  className,
  'aria-label': ariaLabel,
}: SelectProps) {
  const autoId = useId();
  const selectId = id ?? autoId;
  const listboxId = `${selectId}-listbox`;
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const optionRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const typeaheadRef = useRef({ query: '', at: 0 });
  const [open, setOpen] = useState(false);
  const selectedIndex = Math.max(0, options.findIndex(option => option.value === value));
  const [activeIndex, setActiveIndex] = useState(selectedIndex);
  const selected = options.find(option => option.value === value);

  const enabledIndexes = useMemo(
    () => options.map((option, index) => option.disabled ? -1 : index).filter(index => index >= 0),
    [options],
  );

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    return () => document.removeEventListener('mousedown', onPointerDown);
  }, [open]);

  useEffect(() => {
    if (open) optionRefs.current[activeIndex]?.focus();
  }, [activeIndex, open]);

  const openAt = (index: number) => {
    if (disabled || enabledIndexes.length === 0) return;
    setActiveIndex(options[index] && !options[index].disabled ? index : enabledIndexes[0]!);
    setOpen(true);
  };

  const close = (restoreFocus = true) => {
    setOpen(false);
    if (restoreFocus) triggerRef.current?.focus();
  };

  const choose = (index: number) => {
    const option = options[index];
    if (!option || option.disabled) return;
    onChange(option.value);
    close();
  };

  const move = (delta: number) => {
    if (enabledIndexes.length === 0) return;
    const current = enabledIndexes.indexOf(activeIndex);
    const next = enabledIndexes[(current + delta + enabledIndexes.length) % enabledIndexes.length]!;
    setActiveIndex(next);
  };

  const typeahead = (key: string) => {
    const now = Date.now();
    const previous = now - typeaheadRef.current.at < 700 ? typeaheadRef.current.query : '';
    const query = normalize(previous + key);
    typeaheadRef.current = { query, at: now };
    const ordered = [...enabledIndexes.filter(index => index > activeIndex), ...enabledIndexes.filter(index => index <= activeIndex)];
    const match = ordered.find(index => normalize(options[index]!.label).startsWith(query));
    if (match !== undefined) setActiveIndex(match);
  };

  const onTriggerKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp' || event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      openAt(selectedIndex);
    } else if (event.key.length === 1 && !event.metaKey && !event.ctrlKey && !event.altKey) {
      openAt(selectedIndex);
      typeahead(event.key);
    }
  };

  const onOptionKeyDown = (event: React.KeyboardEvent, index: number) => {
    if (event.key === 'ArrowDown') { event.preventDefault(); move(1); }
    else if (event.key === 'ArrowUp') { event.preventDefault(); move(-1); }
    else if (event.key === 'Home') { event.preventDefault(); setActiveIndex(enabledIndexes[0]!); }
    else if (event.key === 'End') { event.preventDefault(); setActiveIndex(enabledIndexes[enabledIndexes.length - 1]!); }
    else if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); }
    else if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); choose(index); }
    else if (event.key === 'Tab') setOpen(false);
    else if (event.key.length === 1 && !event.metaKey && !event.ctrlKey && !event.altKey) typeahead(event.key);
  };

  const field = (
    <div ref={rootRef} className={['ap-select', size === 'sm' ? 'ap-select--sm' : '', className ?? ''].filter(Boolean).join(' ')}>
      <button
        ref={triggerRef}
        id={selectId}
        type="button"
        className="ap-select__trigger"
        disabled={disabled}
        aria-label={(ariaLabel ?? label) ? `${ariaLabel ?? label}: ${selected?.label ?? placeholder ?? ''}` : undefined}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listboxId : undefined}
        onClick={() => open ? setOpen(false) : openAt(selectedIndex)}
        onKeyDown={onTriggerKeyDown}
      >
        <span className={selected ? undefined : 'ap-select__placeholder'}>{selected?.label ?? placeholder ?? ''}</span>
        <ChevronDown aria-hidden="true" />
      </button>
      {open ? (
        <div id={listboxId} className="ap-select__listbox" role="listbox" aria-label={ariaLabel ?? label}>
          {options.map((option, index) => (
            <button
              key={option.value}
              ref={node => { optionRefs.current[index] = node; }}
              type="button"
              role="option"
              aria-selected={option.value === value}
              disabled={option.disabled}
              tabIndex={index === activeIndex ? 0 : -1}
              className={`ap-select__option${index === activeIndex ? ' ap-select__option--active' : ''}`}
              onMouseEnter={() => !option.disabled && setActiveIndex(index)}
              onClick={() => choose(index)}
              onKeyDown={event => onOptionKeyDown(event, index)}
            >
              <span>{option.label}</span>
              {option.value === value ? <Check aria-hidden="true" /> : null}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );

  if (!label) return field;
  return (
    <div className="ap-field">
      <label className="ap-field__label" htmlFor={selectId}>{label}</label>
      {field}
    </div>
  );
}
