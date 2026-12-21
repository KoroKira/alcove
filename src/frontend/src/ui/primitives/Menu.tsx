import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import { ChevronDown } from 'lucide-react';
import './primitives.scss';

export interface MenuItem {
  id: string;
  label: string;
  icon?: React.ReactNode;
  shortcut?: string;
  disabled?: boolean;
  danger?: boolean;
  onSelect: () => void;
}

export interface MenuProps {
  label: React.ReactNode;
  items: MenuItem[];
  ariaLabel?: string;
  align?: 'start' | 'end';
  size?: 'sm' | 'md';
  className?: string;
}

const normalize = (value: string) =>
  value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase();

export function Menu({ label, items, ariaLabel, align = 'start', size = 'md', className }: MenuProps) {
  const menuId = useId();
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const typeaheadRef = useRef({ query: '', at: 0 });
  const [open, setOpen] = useState(false);
  const enabledIndexes = useMemo(
    () => items.map((item, index) => item.disabled ? -1 : index).filter(index => index >= 0),
    [items],
  );
  const [activeIndex, setActiveIndex] = useState(enabledIndexes[0] ?? 0);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    return () => document.removeEventListener('mousedown', onPointerDown);
  }, [open]);

  useEffect(() => {
    if (open) itemRefs.current[activeIndex]?.focus();
  }, [activeIndex, open]);

  const openAt = (index = enabledIndexes[0] ?? 0) => {
    if (enabledIndexes.length === 0) return;
    setActiveIndex(index);
    setOpen(true);
  };
  const close = (restoreFocus = true) => {
    setOpen(false);
    if (restoreFocus) triggerRef.current?.focus();
  };
  const choose = (index: number) => {
    const item = items[index];
    if (!item || item.disabled) return;
    close();
    item.onSelect();
  };
  const move = (delta: number) => {
    const current = enabledIndexes.indexOf(activeIndex);
    setActiveIndex(enabledIndexes[(current + delta + enabledIndexes.length) % enabledIndexes.length]!);
  };
  const typeahead = (key: string) => {
    const now = Date.now();
    const previous = now - typeaheadRef.current.at < 700 ? typeaheadRef.current.query : '';
    const query = normalize(previous + key);
    typeaheadRef.current = { query, at: now };
    const ordered = [...enabledIndexes.filter(index => index > activeIndex), ...enabledIndexes.filter(index => index <= activeIndex)];
    const match = ordered.find(index => normalize(items[index]!.label).startsWith(query));
    if (match !== undefined) setActiveIndex(match);
  };

  return (
    <div ref={rootRef} className={['ap-menu', className ?? ''].filter(Boolean).join(' ')}>
      <button
        ref={triggerRef}
        type="button"
        className={`ap-menu__trigger${size === 'sm' ? ' ap-menu__trigger--sm' : ''}`}
        aria-label={ariaLabel}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
        onClick={() => open ? setOpen(false) : openAt()}
        onKeyDown={event => {
          if (['ArrowDown', 'Enter', ' '].includes(event.key)) { event.preventDefault(); openAt(); }
          else if (event.key === 'ArrowUp') { event.preventDefault(); openAt(enabledIndexes[enabledIndexes.length - 1]); }
        }}
      >
        <span>{label}</span>
        <ChevronDown aria-hidden="true" />
      </button>
      {open ? (
        <div id={menuId} className={`ap-menu__panel ap-menu__panel--${align}`} role="menu" aria-label={ariaLabel}>
          {items.map((item, index) => (
            <button
              key={item.id}
              ref={node => { itemRefs.current[index] = node; }}
              type="button"
              role="menuitem"
              disabled={item.disabled}
              tabIndex={index === activeIndex ? 0 : -1}
              className={`ap-menu__item${item.danger ? ' ap-menu__item--danger' : ''}`}
              onMouseEnter={() => !item.disabled && setActiveIndex(index)}
              onClick={() => choose(index)}
              onKeyDown={event => {
                if (event.key === 'ArrowDown') { event.preventDefault(); move(1); }
                else if (event.key === 'ArrowUp') { event.preventDefault(); move(-1); }
                else if (event.key === 'Home') { event.preventDefault(); setActiveIndex(enabledIndexes[0]!); }
                else if (event.key === 'End') { event.preventDefault(); setActiveIndex(enabledIndexes[enabledIndexes.length - 1]!); }
                else if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); }
                else if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); choose(index); }
                else if (event.key === 'Tab') setOpen(false);
                else if (event.key.length === 1 && !event.metaKey && !event.ctrlKey && !event.altKey) typeahead(event.key);
              }}
            >
              {item.icon ? <span className="ap-menu__icon">{item.icon}</span> : null}
              <span className="ap-menu__label">{item.label}</span>
              {item.shortcut ? <kbd className="ap-kbd">{item.shortcut}</kbd> : null}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
