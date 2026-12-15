import { useEffect, useRef } from 'react';

/**
 * Best-effort true fullscreen for presentation mode (issue #71).
 *
 * Requests fullscreen on the document element so both the canvas overlay
 * (pointer-events: none over Excalidraw) and the pad overlay stay visible.
 * If the browser refuses (iframe without permission, user gesture lost…),
 * presentation still works as a fixed overlay and Escape closes it via the
 * caller's keyboard handler.
 *
 * When fullscreen was entered and the browser leaves it on its own
 * (browser-level Escape, F11…), `onBrowserExit` fires so the caller closes
 * presentation cleanly instead of leaving a half-presenting overlay.
 * On unmount, fullscreen we entered is exited; focus restoration is the
 * caller's job.
 */
export function usePresentationFullscreen(onBrowserExit: () => void): void {
  const exitRef = useRef(onBrowserExit);
  exitRef.current = onBrowserExit;

  useEffect(() => {
    let entered = false;
    let cancelled = false;

    const onChange = () => {
      if (entered && !document.fullscreenElement) {
        entered = false;
        exitRef.current();
      }
    };
    document.addEventListener('fullscreenchange', onChange);

    try {
      const request = document.documentElement.requestFullscreen?.();
      if (request) {
        request
          .then(() => {
            if (cancelled) {
              // Unmounted before the request resolved: undo it.
              if (document.fullscreenElement) {
                document.exitFullscreen?.().catch(() => undefined);
              }
              return;
            }
            entered = true;
          })
          .catch(() => undefined); // overlay fallback, see header comment
      }
    } catch {
      // requestFullscreen can throw synchronously in some embeds.
    }

    return () => {
      cancelled = true;
      document.removeEventListener('fullscreenchange', onChange);
      if (entered && document.fullscreenElement) {
        document.exitFullscreen?.().catch(() => undefined);
      }
    };
  }, []);
}
