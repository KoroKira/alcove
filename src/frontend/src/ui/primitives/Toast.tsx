import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import { IconButton } from './Button';
import './primitives.scss';

export type ToastTone = 'info' | 'success' | 'error' | 'warning';

export interface ToastOptions {
  title?: string | undefined;
  message: string;
  tone?: ToastTone;
  /** ms before auto-dismiss; 0 keeps the toast until closed. */
  duration?: number;
}

interface ToastItem extends Required<Omit<ToastOptions, 'title'>> {
  id: number;
  title?: string | undefined;
}

interface ToastApi {
  toast: (options: ToastOptions) => number;
  dismiss: (id: number) => void;
}

const ToastContext = createContext<ToastApi | null>(null);

/**
 * Replaces native alert()/confirm() feedback: wrap the app once, then
 * `const { toast } = useToast()` anywhere below.
 */
export function ToastProvider({ children }: { children: React.ReactNode }) {
  const { t } = useTranslation();
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const nextId = useRef(1);
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());

  const dismiss = useCallback((id: number) => {
    setToasts(current => current.filter(t => t.id !== id));
    const timer = timers.current.get(id);
    if (timer) {
      clearTimeout(timer);
      timers.current.delete(id);
    }
  }, []);

  const toast = useCallback(
    ({ title, message, tone = 'info', duration = 4500 }: ToastOptions) => {
      const id = nextId.current++;
      setToasts(current => [...current.slice(-4), { id, title, message, tone, duration }]);
      if (duration > 0) {
        timers.current.set(
          id,
          setTimeout(() => dismiss(id), duration),
        );
      }
      return id;
    },
    [dismiss],
  );

  // Clear every pending auto-dismiss on unmount so no timer fires into an
  // unmounted provider.
  useEffect(() => {
    const pending = timers.current;
    return () => {
      pending.forEach(timer => clearTimeout(timer));
      pending.clear();
    };
  }, []);

  const api = useMemo<ToastApi>(() => ({ toast, dismiss }), [toast, dismiss]);

  return (
    <ToastContext.Provider value={api}>
      {children}
      {/* No aria-live on the container: each toast carries role=status/alert,
          which is itself a live region. Nesting both double-announces. */}
      <div className="ap-toasts">
        {toasts.map(item => (
          <div
            key={item.id}
            className={`ap-toast${item.tone !== 'info' ? ` ap-toast--${item.tone}` : ''}`}
            role={item.tone === 'error' ? 'alert' : 'status'}
          >
            <div className="ap-toast__body">
              {item.title ? <div className="ap-toast__title">{item.title}</div> : null}
              <div className="ap-toast__message">{item.message}</div>
            </div>
            <IconButton label={t('common.closeNotification')} size="sm" onClick={() => dismiss(item.id)}>
              <X aria-hidden="true" />
            </IconButton>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

const NOOP_TOAST: ToastApi = { toast: () => -1, dismiss: () => {} };

export function useToast(): ToastApi {
  // Tolérant hors provider (tests, écrans pas encore migrés) : no-op
  // plutôt qu'un crash. L'App monte ToastProvider à la racine.
  return useContext(ToastContext) ?? NOOP_TOAST;
}
