import { defineConfig, loadEnv, type Plugin } from "vite";
import { VitePWA } from 'vite-plugin-pwa';
import { fileURLToPath } from 'node:url';
import fs from 'node:fs';
import zlib from 'node:zlib';
import path from 'node:path';
import {
  OFFLINE_ASSET_CACHE,
  OFFLINE_ASSET_CACHE_MAX_AGE_SECONDS,
  OFFLINE_ASSET_CACHE_MAX_ENTRIES,
  OFFLINE_CACHE_MAX_AGE_SECONDS,
  OFFLINE_FONT_CACHE,
  OFFLINE_FONT_CACHE_MAX_ENTRIES,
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

/**
 * Precompress text assets at build time (perf lots 2026-12-19/20).
 * Self-hosted instances have no Cloudflare edge to compress for
 * them; the backend serves these .br/.gz siblings as
 * content-encoding variants (FrontendStaticFiles in
 * src/backend/main.py, keep the extension list in sync with
 * services/compression.py). Gzip level 9 / brotli quality 11 once
 * at build beats any per-request compression, and mtime 0 keeps
 * builds reproducible. Measured 2026-12-20 on the prod build:
 * shell 224 675 B gzip -> 194 247 B brotli (-13.5 %), Monaco chunk
 * -21 %. A .br sibling is written only when it beats the .gz one,
 * so the server preferring brotli never serves a larger body.
 */
function precompressAssets(): Plugin {
  const COMPRESSIBLE = new Set([
    '.js', '.mjs', '.css', '.html', '.svg', '.json', '.webmanifest', '.txt',
  ]);
  let outDir = path.resolve(HERE, 'dist');
  return {
    name: 'alcove-precompress',
    configResolved(config) {
      outDir = path.resolve(config.root, config.build.outDir);
    },
    closeBundle() {
      let count = 0;
      let brCount = 0;
      let rawBytes = 0;
      let gzBytes = 0;
      let brBytes = 0;
      let bestBytes = 0;
      const walk = (dir: string) => {
        for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
          const full = path.join(dir, entry.name);
          if (entry.isDirectory()) {
            walk(full);
            continue;
          }
          if (!COMPRESSIBLE.has(path.extname(entry.name).toLowerCase())) continue;
          const raw = fs.readFileSync(full);
          if (raw.length < 1024) continue;
          const gz = zlib.gzipSync(raw, { level: 9, mtime: 0 });
          const br = zlib.brotliCompressSync(raw, {
            params: { [zlib.constants.BROTLI_PARAM_QUALITY]: 11 },
          });
          const gzWins = gz.length < raw.length;
          // .br only when it strictly beats both raw and the .gz
          // sibling: server preference is brotli first, so emitting
          // a larger .br would make some clients download more.
          const brWins = br.length < raw.length
            && (!gzWins || br.length < gz.length);
          if (!gzWins && !brWins) continue;
          if (gzWins) fs.writeFileSync(`${full}.gz`, gz);
          if (brWins) fs.writeFileSync(`${full}.br`, br);
          count += 1;
          if (brWins) brCount += 1;
          rawBytes += raw.length;
          gzBytes += gzWins ? gz.length : raw.length;
          brBytes += brWins ? br.length : 0;
          bestBytes += brWins ? br.length : gz.length;
        }
      };
      walk(outDir);
      console.log(
        `[alcove-precompress] ${count} files (${brCount} brotli), ` +
        `${(rawBytes / 1048576).toFixed(1)} MiB -> ` +
        `${(gzBytes / 1048576).toFixed(1)} MiB gzip / ` +
        `${(bestBytes / 1048576).toFixed(1)} MiB best-variant ` +
        `(${(brBytes / 1048576).toFixed(1)} MiB of .br siblings)`,
      );
    },
  };
}

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');

  // Issue #271: bake the release version (package.json SemVer) and the
  // image build id (ALCOVE_BUILD_ID, commit SHA in CI) into the bundle so
  // Settings > About names the exact build a client runs.
  const pkg = JSON.parse(
    fs.readFileSync(path.resolve(HERE, 'package.json'), 'utf8'));

  return {
    define: {
      __ALCOVE_VERSION__: JSON.stringify(pkg.version ?? 'dev'),
      __ALCOVE_BUILD_ID__: JSON.stringify(
        process.env.ALCOVE_BUILD_ID || env.ALCOVE_BUILD_ID || 'local'),
    },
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
      precompressAssets(),
      VitePWA({
        // Keep the registration URL stable: an old worker may serve an old
        // index.html, which cannot discover a differently named new worker.
        filename: 'sw.js',
        // Icons are already in the shell keep-set below; without this
        // the plugin appends them a second time after the transform.
        includeManifestIcons: false,
        injectRegister: 'inline',
        registerType: 'autoUpdate',
        devOptions: { enabled: false },
        workbox: {
          skipWaiting: true,
          clientsClaim: true,
          // Precache ONLY the app shell: the assets index.html itself
          // references (entry + modulepreload vendor chunks + shell CSS),
          // plus the manifest/icons. Globbing every chunk precached all
          // lazy editors (Monaco, Mermaid, Excalidraw, KaTeX) too:
          // 487 entries / 16.3 MiB at install for code most sessions
          // never open (docs/BENCHMARK.md, 2026-12-16). Lazy chunks now
          // enter the bounded CacheFirst runtime cache below when first
          // loaded online, so a pad opened online still reopens
          // offline. The keep-set is derived from the built index.html
          // so chunk renames cannot silently drop a shell file; a
          // missing/empty shell fails the build instead.
          globPatterns: ['**/*.{css,html,ico,js,png,svg,woff2}'],
          // Excalidraw subset fonts: 234 files, ~14 MB — never precached;
          // runtime-cached on first canvas use (route below).
          globIgnores: ['fonts/**'],
          manifestTransforms: [
            (entries) => {
              const html = fs.readFileSync(
                path.resolve(HERE, 'dist/index.html'), 'utf8');
              const shell = new Set<string>([
                'index.html',
                'manifest.webmanifest',
                'favicon.svg',
                'icon-192.png',
                'icon-512.png',
                'auth/popup-close.html',
              ]);
              for (const match of html.matchAll(
                  /(?:src|href)="\/?([^"#?]+)"/g)) {
                shell.add(match[1]);
              }
              const kept = entries.filter((entry) => shell.has(entry.url));
              const keptUrls = new Set(kept.map((entry) => entry.url));
              const missing = [...shell].filter(
                (url) => !keptUrls.has(url)
                  && !url.endsWith('.webmanifest'));
              if (kept.length < 5 || missing.length > 0) {
                throw new Error(
                  'PWA shell precache incomplete: kept ' + kept.length
                  + ', missing ' + (missing.join(' ') || 'none')
                  + ' - refusing to ship a service worker whose '
                  + 'offline shell is broken.');
              }
              // Dedupe (manifest icons arrive twice: glob + manifest).
              const seen = new Set<string>();
              return {
                manifest: kept.filter((entry) => {
                  if (seen.has(entry.url)) return false;
                  seen.add(entry.url);
                  return true;
                }),
                warnings: [],
              };
            },
          ],
          // Guard only: the largest shell chunk is ~0.6 MiB; the limit
          // stays generous so a growing shell is never silently dropped
          // from the precache (the transform above would throw anyway).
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
            // Lazy chunks (Monaco/Mermaid/Excalidraw/KaTeX editors) are
            // no longer precached; CacheFirst on the hashed, immutable
            // /assets/* URLs keeps whatever was actually loaded online
            // available offline, bounded so old deploys do not pile up.
            // Public code only - no API data ever matches this route.
            {
              urlPattern: ({ url }) => url.origin === self.location.origin
                && url.pathname.startsWith('/assets/'),
              handler: 'CacheFirst',
              method: 'GET',
              options: {
                cacheName: OFFLINE_ASSET_CACHE,
                cacheableResponse: { statuses: [200] },
                expiration: {
                  maxEntries: OFFLINE_ASSET_CACHE_MAX_ENTRIES,
                  maxAgeSeconds: OFFLINE_ASSET_CACHE_MAX_AGE_SECONDS,
                  purgeOnQuotaError: true,
                },
              },
            },
            // Excalidraw font subsets, same idea: cached on first canvas
            // use instead of precaching ~14 MB at install.
            {
              urlPattern: ({ url }) => url.origin === self.location.origin
                && url.pathname.startsWith('/fonts/'),
              handler: 'CacheFirst',
              method: 'GET',
              options: {
                cacheName: OFFLINE_FONT_CACHE,
                cacheableResponse: { statuses: [200] },
                expiration: {
                  maxEntries: OFFLINE_FONT_CACHE_MAX_ENTRIES,
                  maxAgeSeconds: OFFLINE_ASSET_CACHE_MAX_AGE_SECONDS,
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
          // sheet; shares land on the capture page, for review before saving.
          share_target: {
            action: '/capture/share',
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
