/// <reference types="vitest" />
import { defineConfig, type Plugin } from 'vitest/config';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));

// Bypass Sass/PostCSS entirely — style imports resolve to an empty module.
// We never assert on visual styling in tests, and booting the CSS pipeline
// forces us onto a newer sass than the app itself pins.
const stubStylesPlugin = (): Plugin => ({
  name: 'stub-styles',
  enforce: 'pre',
  resolveId(id) {
    if (/\.(scss|sass|css)$/.test(id)) return '\0virtual:styles-stub';
    return null;
  },
  load(id) {
    if (id === '\0virtual:styles-stub') return 'export default {};';
    return null;
  },
});

// Kept separate from vite.config.mts to skip the PWA plugin (which walks
// the whole publicDir on startup and slows tests down for zero benefit).
export default defineConfig({
  plugins: [stubStylesPlugin()],
  resolve: {
    alias: [
      { find: '@', replacement: path.resolve(HERE, 'src') },
      { find: /^monaco-editor\/esm\//, replacement: path.resolve(HERE, 'node_modules/monaco-editor/esm') + '/' },
    ],
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.{test,spec}.{ts,tsx}'],
    // Each suite must get a fresh module registry: several suites mock the
    // same shared modules differently per file (api/client, react-i18next,
    // useOllama, aiPrompts). With isolate: false, whichever suite a worker
    // ran first bound those modules for every later suite in that worker,
    // so results depended on worker scheduling / CPU count: Dashboard's
    // apiFetch-only api/client mock left QuizModal's `api` undefined (CI
    // run 71322, quizSaveFailed), and the reverse order left Dashboard
    // with the real client. Slower, but deterministic at any worker count.
    isolate: true,
    // node-01 hosts prod and the Gitea CI runners. Uncapped, vitest forks
    // availableParallelism()-1 = 19 jsdom workers there. Measured on the
    // 170-file suite (2026-12-25): default 31-39 s, 410-418 CPU-s, 5.2 GiB
    // peak tree RSS; 6 workers 44-46 s, 300-317 CPU-s, 2.2 GiB (isolate's
    // per-file jsdom setup grows with the worker count). VITEST_MAX_WORKERS
    // or --maxWorkers overrides it.
    maxWorkers: Number(process.env.VITEST_MAX_WORKERS) || 6,
    // Inline the Excalidraw fork so Vite transforms its JSON imports;
    // externalized, Node rejects them (missing import attribute) and the
    // collab convergence suite cannot load the real reconcileElements.
    server: { deps: { inline: [/@atyrode/] } },
    coverage: {
      reporter: ['text', 'html'],
      exclude: ['node_modules/**', 'dist/**', 'src/test/**', '**/*.d.ts'],
    },
  },
});
