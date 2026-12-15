import { defineConfig, loadEnv, type Plugin } from "vite";
import { VitePWA } from 'vite-plugin-pwa';
import { fileURLToPath } from 'node:url';
import fs from 'node:fs';
import path from 'node:path';
import {
  OFFLINE_CACHE_MAX_AGE_SECONDS,
  OFFLINE_PAD_CACHE,
  OFFLINE_PAD_CACHE_MAX_ENTRIES,
  OFFLINE_USER_CACHE,
  OFFLINE_USER_CACHE_MAX_ENTRIES,
} from './src/lib/offlineCachePolicy';

const HERE = path.dirname(fileURLToPath(import.meta.url));

/**
 * Self-host the Excalidraw font files (anti-slop lot 7 / CSP #105).
 * index.html sets window.EXCALIDRAW_ASSET_PATH='/', so the library builds
 * same-origin /fonts/... URLs; this plugin makes those URLs real by
 * copying the package's dist/prod/fonts into the build output and serving
 * them from node_modules in dev. Without it the library falls back to
 * https://esm.sh, which `font-src 'self'` blocks (console violations,
 * canvas text in a fallback font). The CSP stays unchanged.
 *
 * Self-hosting alone is not enough: createUrls() always appends the
 * esm.sh fallback after the same-origin URL, and Chrome tries every
 * FontFace source, so each load still logs a CSP violation for esm.sh
 * (verified 2026-12-15: 230 violations with local fonts loading fine).
 * The transform below drops that fallback push; if a future
 * @atyrode/excalidraw release changes the shape, the build fails loudly
 * instead of silently reintroducing esm.sh. (Dev pre-bundling bypasses
 * plugin transforms, but the CSP is skipped in Vite dev mode anyway —
 * see services/http_security.py — and excluding the package from
 * optimizeDeps breaks its CJS dependency interop.)
 */
function excalidrawFonts(): Plugin {
  const fontsDir = path.resolve(
    HERE, 'node_modules/@atyrode/excalidraw/dist/prod/fonts');
  let outDir = path.resolve(HERE, 'dist');
  return {
    name: 'alcove-excalidraw-fonts',
    transform(code, id) {
      if (!id.includes('@atyrode/excalidraw') || !code.includes('ASSETS_FALLBACK_URL')) {
        return null;
      }
      const patched = code.replace(
        /\.push\(new URL\(\w+,\s*[\w.]+\.ASSETS_FALLBACK_URL\)\)/g,
        '.push()',
      );
      if (patched === code) {
        throw new Error(
          'Excalidraw ASSETS_FALLBACK_URL push not found — the esm.sh ' +
          'font fallback shape changed; update excalidrawFonts() in ' +
          'vite.config.mts so fonts stay self-hosted.');
      }
      return patched;
    },
    configResolved(config) {
      outDir = path.resolve(config.root, config.build.outDir);
    },
    closeBundle() {
      if (!fs.existsSync(fontsDir)) {
        throw new Error(`Excalidraw fonts not found at ${fontsDir}`);
      }
      fs.cpSync(fontsDir, path.join(outDir, 'fonts'), { recursive: true });
    },
    configureServer(server) {
      server.middlewares.use('/fonts', (req, res, next) => {
        const rel = decodeURIComponent((req.url ?? '').split('?')[0] ?? '');
        const file = path.normalize(path.join(fontsDir, rel));
        if (!file.startsWith(fontsDir) || !fs.existsSync(file)
            || !fs.statSync(file).isFile()) {
          next();
          return;
        }
        res.setHeader('Content-Type', 'font/woff2');
        res.setHeader('Cache-Control', 'public, max-age=31536000, immutable');
        fs.createReadStream(file).pipe(res);
      });
    },
  };
}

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
          // Split the small, always-loaded vendor libs into their own chunks so
          // they load in parallel and cache independently. The large lazy libs
          // are deliberately NOT manual chunks (see note inside): natural
          // splitting behind the lazy pad/canvas components keeps them out of
          // the initial paint.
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
            // NOTE (issue #34): no manual chunks for the big lazy libs
            // (@atyrode/excalidraw, monaco, mermaid, katex). Forcing
            // one parks shared CJS wrappers (React, marked/DOMPurify)
            // inside it, so initial chunks import from the multi-MB
            // chunk and Vite modulepreloads it on the dashboard first
            // paint — measured: excalidraw manual chunk = 1.40 MB gzip
            // preloaded; removing only it moved the same trap to
            // mermaid (1.47 MB gzip). Natural splitting keeps each big
            // lib behind its dynamic import (CanvasView, DocumentPad)
            // and shared code in small shared chunks. Trade-off: more,
            // smaller files in the PWA precache manifest (same total
            // bytes); see docs/CANVAS_PERFORMANCE.md.
          },
        },
      },
    },
    plugins: [
      excalidrawFonts(),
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
          // Excalidraw subset fonts: 234 files, ~14 MB — precaching them
          // would bloat every install; they load on demand instead.
          globIgnores: ['fonts/**'],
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
