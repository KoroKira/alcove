import React from 'react';
import './primitives.scss';

export interface EmptyStateProps {
  icon?: React.ReactNode | undefined;
  title: string;
  description?: string | undefined;
  action?: React.ReactNode | undefined;
}

export function EmptyState({ icon, title, description, action }: EmptyStateProps) {
  return (
    <div className="ap-empty">
      {icon ? <div className="ap-empty__icon" aria-hidden="true">{icon}</div> : null}
      <h3 className="ap-empty__title">{title}</h3>
      {description ? <p className="ap-empty__description">{description}</p> : null}
      {action ? <div className="ap-empty__action">{action}</div> : null}
    </div>
  );
}

export interface SkeletonProps extends React.HTMLAttributes<HTMLDivElement> {
  width?: number | string;
  height?: number | string;
}

export function Skeleton({ width = '100%', height = 16, style, className, ...rest }: SkeletonProps) {
  return (
    <div
      className={['ap-skeleton', className ?? ''].filter(Boolean).join(' ')}
      style={{ width, height, ...style }}
      aria-hidden="true"
      {...rest}
    />
  );
}

export function Kbd({ children }: { children: React.ReactNode }) {
  return <kbd className="ap-kbd">{children}</kbd>;
}

export type BadgeTone = 'neutral' | 'accent' | 'success' | 'danger' | 'warning';

export function Badge({
  tone = 'neutral',
  children,
  className,
}: {
  tone?: BadgeTone;
  children: React.ReactNode;
  className?: string;
}) {
  const classes = ['ap-badge', tone !== 'neutral' ? `ap-badge--${tone}` : '', className ?? '']
    .filter(Boolean)
    .join(' ');
  return <span className={classes}>{children}</span>;
}
