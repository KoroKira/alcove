import { describe, expect, it } from 'vitest';
import {
  isOfflinePadRead,
  isOfflineUserRead,
  OFFLINE_ASSET_CACHE_MAX_AGE_SECONDS,
  OFFLINE_ASSET_CACHE_MAX_ENTRIES,
  OFFLINE_CACHE_MAX_AGE_SECONDS,
  OFFLINE_FONT_CACHE_MAX_ENTRIES,
  OFFLINE_PAD_CACHE_MAX_ENTRIES,
  OFFLINE_USER_CACHE_MAX_ENTRIES,
} from './offlineCachePolicy';

const ORIGIN = 'https://app-alcove.example';
const url = (path: string) => new URL(path, ORIGIN);

describe('isOfflinePadRead', () => {
  it('caches the reads needed to reopen an already-opened pad', () => {
    for (const path of [
      '/api/pad/abc123',
      '/api/pad/abc123/data',
      '/api/pad/abc123/doc',
      '/api/v1/pads/abc123',
      '/api/v1/pads/abc123/content',
    ]) {
      expect(isOfflinePadRead(url(path), ORIGIN), path).toBe(true);
    }
  });

  it('never caches sensitive or non-content pad surfaces', () => {
    for (const path of [
      '/api/pad/abc123/versions',
      '/api/pad/abc123/versions/v1',
      '/api/pad/abc123/backlinks',
      '/api/pad/abc123/sharing',
      '/api/pad/abc123/tags',
      '/api/pad/previews',
      '/api/pad/new',
      '/api/pad/daily',
      '/api/v1/pads',
      '/api/v1/tokens',
      '/api/ai/conversations',
      '/api/users/me',
    ]) {
      expect(isOfflinePadRead(url(path), ORIGIN), path).toBe(false);
    }
  });

  it('never caches cross-origin responses', () => {
    expect(isOfflinePadRead(new URL('https://evil.example/api/pad/abc'), ORIGIN)).toBe(false);
  });
});

describe('isOfflineUserRead', () => {
  it('caches only the pad-list shell', () => {
    expect(isOfflineUserRead(url('/api/users/me'), ORIGIN)).toBe(true);
    expect(isOfflineUserRead(url('/api/auth/status'), ORIGIN)).toBe(true);
    expect(isOfflineUserRead(url('/api/app/config'), ORIGIN)).toBe(true);
    expect(isOfflineUserRead(url('/api/auth/refresh'), ORIGIN)).toBe(false);
    expect(isOfflineUserRead(url('/api/users/me/settings'), ORIGIN)).toBe(false);
    expect(isOfflineUserRead(new URL('https://evil.example/api/users/me'), ORIGIN)).toBe(false);
  });
});

describe('eviction bounds', () => {
  it('keeps both private caches small and short-lived', () => {
    expect(OFFLINE_USER_CACHE_MAX_ENTRIES).toBeLessThanOrEqual(4);
    expect(OFFLINE_PAD_CACHE_MAX_ENTRIES).toBeLessThanOrEqual(60);
    expect(OFFLINE_CACHE_MAX_AGE_SECONDS).toBeLessThanOrEqual(7 * 24 * 60 * 60);
  });

  it('bounds the public runtime asset/font caches', () => {
    // Lazy chunks/fonts are runtime-cached, not precached (16.3 MiB
    // install precache trimmed to the shell, docs/BENCHMARK.md); the
    // caps must stay finite so old deploys cannot accumulate forever.
    expect(OFFLINE_ASSET_CACHE_MAX_ENTRIES).toBeLessThanOrEqual(600);
    expect(OFFLINE_FONT_CACHE_MAX_ENTRIES).toBeLessThanOrEqual(300);
    expect(OFFLINE_ASSET_CACHE_MAX_AGE_SECONDS)
      .toBeLessThanOrEqual(30 * 24 * 60 * 60);
  });
});

describe('vite.config service worker literals', () => {
  it('repeat the tested matchers byte-identically (Workbox serializes them)', async () => {
    const { readFile } = await import('node:fs/promises');
    const { join } = await import('node:path');
    const candidates = [
      join(process.cwd(), 'vite.config.mts'),
      join(process.cwd(), 'src/frontend/vite.config.mts'),
    ];
    let config = '';
    for (const candidate of candidates) {
      try { config = await readFile(candidate, 'utf8'); break; } catch { /* next */ }
    }
    expect(config).not.toBe('');
    // The exact regex literals from offlineCachePolicy, as they must appear
    // self-contained in the serialized urlPattern callbacks.
    expect(config).toContain(String.raw`/^\/api\/pad\/([^/]+)(?:\/(?:data|doc))?$/`);
    expect(config).toContain(String.raw`/^\/api\/v1\/pads\/([^/]+)(?:\/content)?$/`);
    expect(config).toContain(`['new', 'previews', 'daily']`);
    expect(config).toContain(`['/api/users/me', '/api/auth/status', '/api/app/config']`);
    expect(config).toContain('navigateFallbackDenylist');
    // Lazy assets/fonts: CacheFirst runtime routes, shell-only precache.
    expect(config).toContain("url.pathname.startsWith('/assets/')");
    expect(config).toContain("url.pathname.startsWith('/fonts/')");
    expect(config).toContain('manifestTransforms');
  });
});
