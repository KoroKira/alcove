import React, { useEffect, useId, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import { IconButton } from './Button';
import './primitives.scss';

export interface DialogProps {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: string;
  children?: React.ReactNode;
  footer?: React.ReactNode;
  closeLabel?: string;
}

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Modal dialog: overlay token, Escape to close, focus trap + restore. */
export function Dialog({ open, onClose, title, description, children, footer, closeLabel }: DialogProps) {
  const { t } = useTranslation();
  const dialogRef = useRef<HTMLDivElement>(null);
  const previouslyFocused = useRef<Element | null>(null);
  // Inline onClose callbacks change identity on every parent render; keeping
  // the latest in a ref lets the effect depend on `open` alone, so focus and
  // scroll lock are not torn down/rebuilt while the dialog stays open.
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const titleId = useId();
  const descriptionId = useId();

  useEffect(() => {
    if (!open) return;
    previouslyFocused.current = document.activeElement;
    const node = dialogRef.current;
    // Focus the dialog itself (labelledby its title), not its first
    // control: that used to be the header close button, so a screen
    // reader announced "Fermer" with no idea which dialog had opened.
    node?.focus();

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        // An open Select listbox or Menu panel inside the dialog is
        // the topmost surface: Escape closes it alone, the dialog
        // stays open.
        const target = event.target;
        if (target instanceof Element && target.closest('.ap-select__listbox, .ap-menu__panel')) return;
        // Topmost surface wins: don't let a view behind the dialog
        // (dashboard, pad) also react to the same Escape.
        event.preventDefault();
        event.stopPropagation();
        onCloseRef.current();
        return;
      }
      if (event.key !== 'Tab' || !node) return;
      const focusable = Array.from(node.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (focusable.length === 0) {
        event.preventDefault();
        return;
      }
      const firstEl = focusable[0];
      const lastEl = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (event.shiftKey && (active === firstEl || active === node || !node.contains(active))) {
        event.preventDefault();
        lastEl?.focus();
      } else if (!event.shiftKey && (active === lastEl || !node.contains(active))) {
        event.preventDefault();
        firstEl?.focus();
      }
    }

    document.addEventListener('keydown', onKeyDown, true);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', onKeyDown, true);
      document.body.style.overflow = previousOverflow;
      if (previouslyFocused.current instanceof HTMLElement) previouslyFocused.current.focus();
    };
  }, [open]);

  if (!open) return null;

  return (
    <div
      className="ap-dialog-overlay"
      onMouseDown={event => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        className="ap-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descriptionId : undefined}
        tabIndex={-1}
      >
        <div className="ap-dialog__header">
          <h2 className="ap-dialog__title" id={titleId}>
            {title}
          </h2>
          <IconButton label={closeLabel ?? t('common.close')} size="sm" onClick={onClose}>
            <X aria-hidden="true" />
          </IconButton>
        </div>
        {description ? (
          <p className="ap-dialog__description" id={descriptionId}>
            {description}
          </p>
        ) : null}
        {children}
        {footer ? <div className="ap-dialog__footer">{footer}</div> : null}
      </div>
    </div>
  );
}
