import { useEffect, useState } from 'react';

/** Phone-width layout breakpoint (issue #117), tracked live so rotating
 *  or resizing across it swaps models. Same query App.tsx uses for the
 *  bottom thumb bar; components that only need a shorter label on a
 *  phone (placeholders, command names) share it instead of re-rolling
 *  their own matchMedia listener. */
export function useIsPhone(): boolean {
  const [isPhone, setIsPhone] = useState(
    () => typeof window !== 'undefined'
      && typeof window.matchMedia === 'function'
      && window.matchMedia('(max-width: 768px)').matches,
  );
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(max-width: 768px)');
    const onChange = (e: MediaQueryListEvent) => setIsPhone(e.matches);
    setIsPhone(mq.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);
  return isPhone;
}
