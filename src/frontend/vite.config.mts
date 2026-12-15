import { defineConfig, loadEnv } from "vite";
import { VitePWA } from 'vite-plugin-pwa';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import {
  OFFLINE_CACHE_MAX_AGE_SECONDS,
  OFFLINE_PAD_CACHE,
  OFFLINE_PAD_CACHE_MAX_ENTRIES,
  OFFLINE_USER_CACHE,
  OFFLINE_USER_CACHE_MAX_ENTRIES,
} from './src/lib/offlineCachePolicy';

const HERE = path.dirname(fileURLToPath(import.meta.url));

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');

  return {
    server: {
      port: 3003,
      open: false,
      proxy: {
        '/api': {
          target: 'http://localhost:8000',
          changeOrigin: false,
        },
        '/ws': {
          target: 'ws://localhost:8000',
          ws: true,
          changeOrigin: false,
        },
        '/posthog': {
          target: 'https://eu.i.posthog.com',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/posthog/, ''),
        },
      },
    },
    publicDir: "public",
    resolve: {
      // monaco-editor 0.5x's `exports` map hides its deep `esm/vs/...` files, which
      // monaco-vim (and our editor.api import) need. Alias the prefix to the real
      // files so we bundle only Monaco's core + markdown (not all 60+ languages).
      alias: [
        { find: /^monaco-editor\/esm\//, replacement: path.resolve(HERE, 'node_modules/monaco-editor/esm') + '/' },
      ],
    },
    optimizeDeps: {
      esbuildOptions: {
        target: "es2022",
        treeShaking: true,
      },
    },
    build: {
      chunkSizeWarningLimit: 1600,
      rollupOptions: {
        output: {
          // Split the large, self-contained vendor libs into their own chunks so
          // they load in parallel and cache independently. Combined with the
          // lazy-loaded pad components, the initial canvas view no longer pays
          // for Monaco/Mermaid/KaTeX (only pulled when a document pad opens).
          manualChunks(id: string) {
            if (!id.includes('node_modules')) return;
            // Shared small libs first: without this, Rollup parks e.g.
            // DOMPurify inside the mermaid chunk (also used there), and the
            // initial bundle then modulepreloads all 5.5 MB of mermaid —
            // and 3.3 MB of monaco — for a single shared symbol.
            if (/node_modules\/(react|react-dom|scheduler)\//.test(id)) return 'react-vendor';
            if (id.includes('@tanstack')) return 'query-vendor';
            if (id.includes('dompurify') || id.includes('/marked/')) return 'markdown-vendor';
            if (id.includes('i18next')) return 'i18n-vendor';
            if (id.includes('@atyrode/excalidraw')) return 'excalidraw';
            if (id.includes('monaco')) return 'monaco';
            if (id.includes('mermaid')) return 'mermaid';
            if (id.includes('katex')) return 'katex';
          },
        },
      },
    },
    plugins: [
      VitePWA({
        // Keep the registration URL stable: an old worker may serve an old
        // index.html, which cannot discover a differently named new worker.
        filename: 'sw.js',
        injectRegister: 'inline',
        registerType: 'autoUpdate',
        devOptions: { enabled: false },
        workbox: {
          skipWaiting: true,
          clientsClaim: true,
          // Precache the JS chunks as well as the app shell: index.html
          // module-preloads the vendor chunks on the first visit, so omitting
          // them makes a PWA reload fail when the network is unavailable.
          globPatterns: ['**/*.{css,html,ico,js,png,svg,woff2}'],
          // Mermaid is currently the largest vendor chunk (about 5.5 MiB).
          maximumFileSizeToCacheInBytes: 6 * 1024 * 1024,
          // Offline reload of any SPA route (/, /capture, deep links)
          // serves the precached shell; API/auth/ws navigations never do.
          navigateFallback: '/index.html',
          navigateFallbackDenylist: [/^\/api\//, /^\/auth\//, /^\/ws(?:\/|$)/],
          // Offline reading (issue #53): NetworkFirst so a reconnect
          // always revalidates before any cached read is trusted, GET
          // only, 200 only, bounded entries + max age (expiration plugin
          // evicts oldest first). The urlPattern callbacks must stay
          // self-contained literals: Workbox serializes them into sw.js,
          // so an imported matcher would be an undefined reference there.
          // offlineCachePolicy.test.ts asserts these literals match the
          // tested policy in src/lib/offlineCachePolicy.ts exactly.
          runtimeCaching: [
            {
              urlPattern: ({ url }) => url.origin === self.location.origin
                && ['/api/users/me', '/api/auth/status', '/api/app/config'].includes(url.pathname),
              handler: 'NetworkFirst',
              method: 'GET',
              options: {
                cacheName: OFFLINE_USER_CACHE,
                networkTimeoutSeconds: 3,
                cacheableResponse: { statuses: [200] },
                expiration: {
                  maxEntries: OFFLINE_USER_CACHE_MAX_ENTRIES,
                  maxAgeSeconds: OFFLINE_CACHE_MAX_AGE_SECONDS,
                  purgeOnQuotaError: true,
                },
              },
            },
            {
              urlPattern: ({ url }) => {
                if (url.origin !== self.location.origin) return false;
                const match = /^\/api\/pad\/([^/]+)(?:\/(?:data|doc))?$/.exec(url.pathname)
                  || /^\/api\/v1\/pads\/([^/]+)(?:\/content)?$/.exec(url.pathname);
                return !!match && !['new', 'previews', 'daily'].includes(match[1] ?? '');
              },
              handler: 'NetworkFirst',
              method: 'GET',
              options: {
                cacheName: OFFLINE_PAD_CACHE,
                networkTimeoutSeconds: 3,
                cacheableResponse: { statuses: [200] },
                expiration: {
                  maxEntries: OFFLINE_PAD_CACHE_MAX_ENTRIES,
                  maxAgeSeconds: OFFLINE_CACHE_MAX_AGE_SECONDS,
                  purgeOnQuotaError: true,
                },
              },
            },
          ],
        },
        manifest: {
          name: 'Alcove',
          short_name: 'Alcove',
          description: 'Votre espace de travail visuel',
          theme_color: '#534ab7',
          background_color: '#1e1e2e',
          display: 'standalone',
          orientation: 'any',
          start_url: '/',
          // Web Share Target: installed Alcove appears in the mobile share
          // sheet; shares land on the capture page, which saves immediately.
          share_target: {
            action: '/capture',
            method: 'GET',
            enctype: 'application/x-www-form-urlencoded',
            params: { title: 'title', text: 'text', url: 'url' },
          },
          icons: [
            { src: '/icon-192.png', sizes: '192x192', type: 'image/png' },
            { src: '/icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'any maskable' },
          ],
        },
      }),
    ],
  };
});
