import { useState, useEffect, useCallback, useRef } from 'react';
import { apiFetch } from '../api/client';
import { useAppConfig } from './useAppConfig';

// Same-origin Ollama proxy; an operator can opt into a device-local URL by setting
// `localStorage.setItem('alcove_ollama_url', 'http://...')`.
// Explicit 127.0.0.1 (not "localhost") to avoid IPv6-first resolution stalls
// on macOS where Ollama binds v4-only.
function getOllamaOverride(): string | null {
  try {
    const override = localStorage.getItem('alcove_ollama_url');
    if (override && override.trim()) return override.trim().replace(/\/$/, '');
  } catch { /* SSR / privacy mode — fall through */ }
  return null;
}

export function getOllamaUrl(): string {
  const override = getOllamaOverride();
  if (override) return override;
  // Same-origin proxy: works from every device, avoids mixed-content/PNA and
  // lets the homelab operator choose the inference machine server-side.
  return '/api/ai/ollama';
}

export interface OllamaModel {
  name: string;
  size: number;
  modified: string;
}

export interface OllamaStatus {
  models: OllamaModel[];
  modelNames: string[];
  chatModelNames: string[];
  defaultModel: string;
  available: boolean | null;
  /** Kept for API compat; the browser can no longer auto-start Ollama, so
   * this is always false now. */
  starting: boolean;
  refresh: () => void;
}

/** Embedding-only models cannot answer chat/completion requests. */
export function isEmbeddingModel(name: string): boolean {
  return /(^|[-_:])(embed|embedding|bge|e5|gte)([-_:]|$)|nomic-embed/i.test(name);
}

export function pickChatModel(modelNames: string[], preferred = 'llama3.2'): string | null {
  const chatModels = modelNames.filter(name => !isEmbeddingModel(name));
  if (!chatModels.length) return null;
  if (chatModels.includes(preferred)) return preferred;
  const canonical = (name: string) => name.replace(/:latest$/i, '');
  return chatModels.find(name => canonical(name) === canonical(preferred)) ?? chatModels[0] ?? null;
}

/**
 * Poll Ollama through Alcove's authenticated proxy, or an explicit device-local
 * URL override. The server configuration selects the default inference host.
 *
 * `defaultModel` is fetched once from the server's preamble endpoint so admin
 * config (OLLAMA_DEFAULT_MODEL) still drives the initial pick.
 */
export function useOllamaModels(enabled = true): OllamaStatus {
  const [status, setStatus] = useState<Omit<OllamaStatus, 'refresh'>>({
    models: [],
    modelNames: [],
    chatModelNames: [],
    defaultModel: 'llama3.2',
    available: null,
    starting: false,
  });
  const defaultRef = useRef<string | null>(null);

  // The public demo runs no Ollama by design (see ollamaEnabled in
  // /api/app/config): polling the same-origin proxy there only produces a
  // 503 every 30 s per visitor, which trips the 5xx monitoring. Wait for
  // the config before the first poll so a demo session never fires one;
  // a failed config fetch falls back to probing, as before, and an
  // explicit device-local override always polls the visitor's own Ollama.
  // Older backends without ollamaEnabled fall back to demoMode.
  const { config, isConfigError } = useAppConfig(enabled);
  const hasOverride = getOllamaOverride() !== null;
  const serverOllamaEnabled = config
    ? (config.ollamaEnabled ?? !config.demoMode)
    : undefined;
  const pollingEnabled = enabled
    && (hasOverride || isConfigError || serverOllamaEnabled === true);
  const serverDisabled = enabled && !hasOverride && serverOllamaEnabled === false;

  const refresh = useCallback(async () => {
    // Both endpoints sit behind auth (the same-origin Ollama proxy included),
    // so polling before sign-in only produces 401 console errors — e.g. the
    // first-launch onboarding mounts behind the auth modal. Callers that know
    // the session state pass enabled=false until authenticated.
    if (!pollingEnabled) return;
    // Fetch server-side default model once — cheap, and it lets admins pick
    // the preferred model from an env var without touching client code.
    if (defaultRef.current === null) {
      try {
        const r = await apiFetch('/api/ai/chat/preamble');
        if (r.ok) {
          const j = await r.json();
          defaultRef.current = j.default_model || 'llama3.2';
        } else {
          defaultRef.current = 'llama3.2';
        }
      } catch {
        defaultRef.current = 'llama3.2';
      }
    }

    try {
      const url = getOllamaUrl();
      const ctrl = new AbortController();
      const timeoutId = setTimeout(() => ctrl.abort(), 3000);
      const resp = await fetch(`${url}/api/tags`, { signal: ctrl.signal });
      clearTimeout(timeoutId);
      if (!resp.ok) throw new Error(`Ollama /api/tags returned ${resp.status}`);
      const raw = (await resp.json()).models ?? [];
      const models: OllamaModel[] = raw.map((m: { name: string; size?: number; modified_at?: string }) => ({
        name: m.name,
        size: m.size ?? 0,
        modified: m.modified_at ?? '',
      }));
      setStatus({
        models,
        modelNames: models.map(m => m.name),
        chatModelNames: models.map(m => m.name).filter(name => !isEmbeddingModel(name)),
        defaultModel: defaultRef.current || 'llama3.2',
        available: true,
        starting: false,
      });
    } catch {
      setStatus(s => ({
        ...s,
        available: false,
        starting: false,
        defaultModel: defaultRef.current || 'llama3.2',
      }));
    }
  }, [pollingEnabled]);

  useEffect(() => {
    if (!pollingEnabled) return;
    refresh();
    // Re-check every 30s so the UI unlocks automatically when the user starts
    // Ollama on their machine after the app was already loaded.
    const id = setInterval(refresh, 30000);
    return () => clearInterval(id);
  }, [pollingEnabled, refresh]);

  // Server-disabled (demo) is a known offline state, not "still checking":
  // AI surfaces render their offline state immediately, with zero requests.
  return { ...status, available: serverDisabled ? false : status.available, refresh };
}

/**
 * Stream a chat completion from the user's local Ollama, directly from the
 * browser. `messages` is passed through as-is to Ollama's /api/chat — the
 * caller is responsible for prepending the system-prompt preamble fetched
 * from `/api/ai/chat/preamble`.
 */
export async function streamLocalOllamaChat(
  model: string,
  messages: { role: string; content: string }[],
  onChunk: (text: string) => void,
  signal?: AbortSignal,
): Promise<void> {
  const url = getOllamaUrl();
  const resp = await fetch(`${url}/api/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model, messages, stream: true }),
    signal: signal ?? null,
  });

  if (!resp.ok || !resp.body) {
    throw new Error(`L’assistant IA est indisponible (${resp.status}). Vérifiez le service Ollama configuré pour Alcove et le modèle choisi, puis réessayez.`);
  }

  // Ollama streams NDJSON — one JSON object per line, no `data:` prefix.
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buf = '';

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const lines = buf.split('\n');
    buf = lines.pop() ?? '';
    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      try {
        const json = JSON.parse(trimmed);
        if (json.error) throw new Error(json.error);
        const text: string = json.message?.content ?? '';
        if (text) onChunk(text);
        if (json.done) return;
      } catch (e: unknown) {
        if (e instanceof SyntaxError) continue; // partial line, wait for more
        throw e;
      }
    }
  }
}



/**
 * Fetch the merged system prompt (BASE + agent-memory pads) from the server.
 * The caller is expected to concatenate the user's own custom_prompt on top
 * before sending it as a system message to Ollama.
 */
export async function fetchChatPreamble(): Promise<{ system: string; defaultModel: string }> {
  const r = await apiFetch('/api/ai/chat/preamble');
  if (!r.ok) throw new Error(`Preamble fetch failed (${r.status})`);
  const j = await r.json();
  return { system: j.system || '', defaultModel: j.default_model || 'llama3.2' };
}

/** Resolve a usable installed chat model, repairing stale browser preferences. */
export async function resolveAvailableChatModel(preferred?: string): Promise<string> {
  let serverDefault = 'llama3.2';
  try { serverDefault = (await fetchChatPreamble()).defaultModel; } catch { /* use fallback */ }

  const resp = await fetch(`${getOllamaUrl()}/api/tags`);
  if (!resp.ok) throw new Error(`Impossible de lire les modèles IA (${resp.status})`);
  const raw = (await resp.json()).models ?? [];
  const names = raw.map((m: { name: string }) => m.name);
  const selected = pickChatModel(names, !preferred || isEmbeddingModel(preferred) ? serverDefault : preferred);
  if (!selected) throw new Error('Aucun modèle de génération n’est installé (seulement un modèle d’embedding).');
  return selected;
}


/**
 * One-shot (non-streaming) chat completion against local Ollama. Returns the
 * full assistant `content` string. Used by pad AI actions that don't need
 * incremental UI updates (tags, title, JSON extraction, single-diagram gen).
 *
 * `format` maps to Ollama's structured-output flag: pass `'json'` to force
 * strict JSON, else omit for free-form text.
 */
export async function oneShotLocalOllama(
  model: string,
  messages: { role: string; content: string }[],
  opts: { format?: 'json'; timeoutMs?: number } = {},
): Promise<string> {
  const url = getOllamaUrl();
  const ctrl = new AbortController();
  const timeoutId = opts.timeoutMs ? setTimeout(() => ctrl.abort(), opts.timeoutMs) : null;
  try {
    const resp = await fetch(`${url}/api/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model, messages, stream: false, ...(opts.format ? { format: opts.format } : {}) }),
      signal: ctrl.signal,
    });
    if (!resp.ok) throw new Error(`Ollama one-shot failed (${resp.status})`);
    const j = await resp.json();
    return (j.message?.content ?? '') as string;
  } finally {
    if (timeoutId) clearTimeout(timeoutId);
  }
}
