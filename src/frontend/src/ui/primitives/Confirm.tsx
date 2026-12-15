import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from './Button';
import { Dialog } from './Dialog';
import './primitives.scss';

export interface ConfirmOptions {
  title: string;
  message?: string;
  confirmLabel?: string;
  danger?: boolean;
}

export type ConfirmFn = (options: ConfirmOptions) => Promise<boolean>;

interface PendingConfirm extends ConfirmOptions {
  resolve: (confirmed: boolean) => void;
}

const ConfirmContext = createContext<ConfirmFn | null>(null);

/**
 * Async replacement for native confirm(): mount once at the app root
 * (next to ToastProvider), then `const confirm = useConfirm()` and
 * `if (await confirm({ title, message, danger: true })) { ... }`.
 * Living at the root matters: callers such as the tab context menu
 * unmount as soon as the action fires, so the dialog must outlive them.
 * Requests queue up; Escape, overlay click and Cancel all resolve false.
 */
export function ConfirmProvider({ children }: { children: React.ReactNode }) {
  const { t } = useTranslation();
  const [queue, setQueue] = useState<PendingConfirm[]>([]);
  const queueRef = useRef(queue);
  queueRef.current = queue;

  const confirm = useCallback<ConfirmFn>(
    options =>
      new Promise<boolean>(resolve => {
        setQueue(current => [...current, { ...options, resolve }]);
      }),
    [],
  );

  // Never leave a caller awaiting forever if the provider unmounts.
  useEffect(
    () => () => {
      queueRef.current.forEach(pending => pending.resolve(false));
    },
    [],
  );

  const current = queue[0];
  const settle = (confirmed: boolean) => {
    if (!current) return;
    current.resolve(confirmed);
    setQueue(rest => rest.slice(1));
  };

  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      {current ? (
        <Dialog
          open
          onClose={() => settle(false)}
          title={current.title}
          {...(current.message !== undefined ? { description: current.message } : {})}
          footer={
            <>
              <Button variant="ghost" onClick={() => settle(false)}>
                {t('common.cancel')}
              </Button>
              <Button variant={current.danger ? 'danger' : 'primary'} onClick={() => settle(true)}>
                {current.confirmLabel ?? t('common.confirm')}
              </Button>
            </>
          }
        />
      ) : null}
    </ConfirmContext.Provider>
  );
}

// Hors provider (tests, écrans pas encore migrés) : on refuse plutôt que
// de laisser passer une action destructive sans confirmation, comme
// useToast tolère l'absence de provider. L'App monte ConfirmProvider.
const NOOP_CONFIRM: ConfirmFn = () => Promise.resolve(false);

export function useConfirm(): ConfirmFn {
  return useContext(ConfirmContext) ?? NOOP_CONFIRM;
}
