import { useEffect, useRef, useState } from 'react';

/**
 * Track browser connectivity for the offline reading mode (issue #53).
 * `onReconnect` fires once per real offline -> online transition (never
 * on mount), so the caller can resync instead of trusting cached reads.
 */
export function useNetworkStatus(onReconnect?: () => void): { isOffline: boolean } {
  const [isOffline, setIsOffline] = useState(
    () => typeof navigator !== 'undefined' && !navigator.onLine,
  );
  const wasOfflineRef = useRef(isOffline);
  const onReconnectRef = useRef(onReconnect);
  onReconnectRef.current = onReconnect;

  useEffect(() => {
    const onOffline = () => {
      wasOfflineRef.current = true;
      setIsOffline(true);
    };
    const onOnline = () => {
      setIsOffline(false);
      if (!wasOfflineRef.current) return;
      wasOfflineRef.current = false;
      onReconnectRef.current?.();
    };
    window.addEventListener('offline', onOffline);
    window.addEventListener('online', onOnline);
    return () => {
      window.removeEventListener('offline', onOffline);
      window.removeEventListener('online', onOnline);
    };
  }, []);

  return { isOffline };
}
