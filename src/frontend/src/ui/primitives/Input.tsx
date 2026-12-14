import React, { forwardRef, useId } from 'react';
import './primitives.scss';

export interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label?: string;
  hint?: string;
  error?: string;
}

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  { label, hint, error, id, className, 'aria-describedby': externalDescribedBy, ...rest },
  ref,
) {
  const autoId = useId();
  const inputId = id ?? autoId;
  const hintId = hint ? `${inputId}-hint` : undefined;
  const errorId = error ? `${inputId}-error` : undefined;
  const describedBy =
    [externalDescribedBy, errorId, hintId].filter(Boolean).join(' ') || undefined;

  const field = (
    <input
      ref={ref}
      id={inputId}
      className={['ap-input', className ?? ''].filter(Boolean).join(' ')}
      aria-invalid={error ? true : undefined}
      aria-describedby={describedBy}
      {...rest}
    />
  );

  if (!label && !hint && !error) return field;
  return (
    <div className="ap-field">
      {label ? (
        <label className="ap-field__label" htmlFor={inputId}>
          {label}
        </label>
      ) : null}
      {field}
      {error ? (
        <span className="ap-field__error" id={errorId} role="alert">
          {error}
        </span>
      ) : hint ? (
        <span className="ap-field__hint" id={hintId}>
          {hint}
        </span>
      ) : null}
    </div>
  );
});
