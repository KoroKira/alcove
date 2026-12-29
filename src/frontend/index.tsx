import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { I18nextProvider } from 'react-i18next';

// Excalidraw CSS is imported by the lazy CanvasView chunk (issue #34).
import "./index.scss";

import App from "./src/App";
import AuthGate from "./src/AuthGate";
import ErrorBoundary from './src/ui/ErrorBoundary';
import i18n, { ensureInitialLanguage } from './src/i18n';
import { installVisualViewportVars } from './src/lib/visualViewport';
import { installPreloadErrorRecovery } from './src/lib/staleBundleRecovery';
import { installServiceWorkerAutoUpdate } from './src/lib/serviceWorkerUpdate';

const queryClient = new QueryClient();

// Publish the visible-viewport slice for keyboard-aware mobile layouts
// (--ap-vv-height / --ap-kb-inset, issue #117) before first render.
installVisualViewportVars();

// A deploy deletes the previous build's hashed chunks; a page (or
// service-worker shell) still running that build then fails lazy
// loads with "Unable to preload CSS/JS ...". Recover with one
// guarded automatic reload instead of the raw crash screen.
installPreloadErrorRecovery();

// Complete the autoUpdate contract the inline registration snippet
// leaves unfinished: reload once when a new worker takes over, and
// check for updates when a resumed PWA returns to the foreground.
// Production only: dev purges service workers instead (below).
if (!import.meta.env.DEV) installServiceWorkerAutoUpdate();

// In dev, a service worker registered by a past *production* build persists on
// this origin and will keep serving stale precached JS/CSS — which silently
// masks every source change (the exact "my fix didn't show up" symptom).
// Unregister any SW and drop its caches when running against the dev server.
async function purgeStaleServiceWorkers() {
  if (!import.meta.env.DEV) return;
  try {
    if ('serviceWorker' in navigator) {
      const regs = await navigator.serviceWorker.getRegistrations();
      if (regs.length) {
        await Promise.all(regs.map(r => r.unregister()));
        if ('caches' in window) {
          const keys = await caches.keys();
          await Promise.all(keys.map(k => caches.delete(k)));
        }
        // A controlled page keeps using the old SW until the next load — reload once.
        if (navigator.serviceWorker.controller) {
          console.warn('[alcove] Removed a stale service worker — reloading for fresh assets.');
          location.reload();
        }
      }
    }
  } catch (e) {
    console.error('[alcove] SW purge failed:', e);
  }
}

async function initApp() {
  const isDesignPlayground =
    import.meta.env.DEV && window.location.pathname === "/dev/design";
  if (!isDesignPlayground) await purgeStaleServiceWorkers();
  // Only the active locale chunk ships at boot (lazy locales lot);
  // await it so the first paint never flashes translation keys.
  await ensureInitialLanguage();
  const rootElement = document.getElementById("root")!;
  const root = createRoot(rootElement);
  // Internal design-system playground: dev server only, never in prod builds.
  if (isDesignPlayground) {
    const { default: DesignPlayground } = await import("./src/ui/primitives/DesignPlayground");
    root.render(
      <StrictMode>
        <DesignPlayground />
      </StrictMode>,
    );
    return;
  }
  // Zero-friction capture page (bookmarklet + PWA share target): render the
  // lightweight capture UI instead of the full canvas app.
  const isCapturePage = ['/capture', '/capture/share'].includes(window.location.pathname);
  const CapturePage = isCapturePage
    ? (await import('./src/ui/CapturePage')).default
    : null;
  // Guest share-link page (#63): read/comment without an account.
  // Rendered instead of the full app, like /capture; the token lives
  // in the URL fragment and never reaches the server.
  const isGuestPage =
    window.location.pathname === '/guest'
    || window.location.pathname.startsWith('/guest/');
  const GuestPage = isGuestPage
    ? (await import('./src/ui/GuestPage')).default
    : null;
  root.render(
    <StrictMode>
      <ErrorBoundary>
        <I18nextProvider i18n={i18n}>
          <QueryClientProvider client={queryClient}>
            {GuestPage ? (
              <GuestPage />
            ) : CapturePage ? (
              <CapturePage />
            ) : (
              <>
                <AuthGate />
                <App />
              </>
            )}
          </QueryClientProvider>
        </I18nextProvider>
      </ErrorBoundary>
    </StrictMode>,
  );
}

initApp().catch(console.error);
