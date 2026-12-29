import i18n from '../i18n';

export type ApiErrorKind = 'http' | 'network' | 'timeout';

/**
 * Merge caller headers over `base` and add `Accept-Language` with the
 * active UI language (i18n.language) unless the caller already set it
 * (any casing). The server localizes its responses (errors, seeded
 * content, mail) from this header; without it, it can only guess from
 * the browser's own Accept-Language, which disagrees with the UI
 * language whenever the user picked one explicitly. Plain-object
 * headers stay plain objects; Headers/array forms keep their shape.
 */
function withAcceptLanguage(
  base: Record<string, string>,
  extra: HeadersInit | undefined,
): HeadersInit {
  const lang = i18n.language;
  if (extra instanceof Headers) {
    const merged = new Headers(base);
    extra.forEach((value, key) => merged.set(key, value));
    if (lang && !merged.has('accept-language')) merged.set('Accept-Language', lang);
    return merged;
  }
  if (Array.isArray(extra)) {
    const merged: [string, string][] = [...Object.entries(base), ...extra];
    if (lang && !merged.some(([key]) => key.toLowerCase() === 'accept-language')) {
      merged.push(['Accept-Language', lang]);
    }
    return merged;
  }
  const merged: Record<string, string> = { ...base, ...(extra ?? {}) };
  if (lang && !Object.keys(merged).some(key => key.toLowerCase() === 'accept-language')) {
    merged['Accept-Language'] = lang;
  }
  return merged;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code?: string | undefined;
  readonly kind: ApiErrorKind;
  readonly detail?: unknown;

  constructor(
    message: string,
    status: number,
    code?: string,
    kind: ApiErrorKind = 'http',
    detail?: unknown,
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.kind = kind;
    this.detail = detail;
  }

  /** Transient failures worth retrying: network, timeout, 408/429/5xx. */
  get retryable(): boolean {
    return this.kind !== 'http'
      || this.status === 408
      || this.status === 429
      || this.status >= 500;
  }
}

export interface ApiRequestOptions extends Omit<RequestInit, 'body' | 'signal'> {
  signal?: AbortSignal | null | undefined;
  /** JSON-serializable body (objects) or a raw BodyInit passed through. */
  body?: unknown;
  /** Extra attempts for idempotent methods on transient failures. Default 2 for GET/HEAD, 0 otherwise. */
  retries?: number;
  /** Base backoff in ms, doubled each attempt with jitter. Default 300. */
  retryDelayMs?: number;
  /** Abort the request after this many ms. Combines with `signal`. */
  timeoutMs?: number;
  /** Injectable for tests. */
  sleep?: (ms: number) => Promise<void>;
}

const IDEMPOTENT = new Set(['GET', 'HEAD', 'PUT', 'DELETE', 'OPTIONS']);

/**
 * Offline reading is read-only (issue #53): a pad write attempted without
 * network fails immediately with a typed 'offline' error instead of
 * hanging, timing out obscurely, or looking saved. Editors keep their
 * local draft and retry on reconnect (useRetryOnReconnect); nothing is
 * queued silently here. Reads still go through: the service worker
 * answers them from the bounded offline cache when it can.
 */
const OFFLINE_WRITE_GUARDED = /^\/api\/(?:pad(?:\/|$)|users(?:\/|$)|v1\/(?:pads(?:\/|$)|capture(?:\/|$)))/;

export function assertOnlineForWrite(method: string, path: string): void {
  if (method === 'GET' || method === 'HEAD' || method === 'OPTIONS') return;
  if (typeof navigator === 'undefined' || navigator.onLine) return;
  const pathname = path.startsWith('http') ? new URL(path).pathname : path.split('?')[0] ?? path;
  if (!OFFLINE_WRITE_GUARDED.test(pathname)) return;
  throw new ApiError(
    'Offline: changes are not saved until the connection returns',
    0,
    'offline',
    'network',
  );
}

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

function combineSignal(
  signal: AbortSignal | null | undefined,
  timeoutMs: number | undefined,
): { signal?: AbortSignal | undefined; timedOut: () => boolean; cleanup: () => void } {
  if (!timeoutMs) return { signal: signal ?? undefined, timedOut: () => false, cleanup: () => {} };
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  const onAbort = () => controller.abort(signal?.reason);
  if (signal) {
    if (signal.aborted) controller.abort(signal.reason);
    else signal.addEventListener('abort', onAbort, { once: true });
  }
  return {
    signal: controller.signal,
    timedOut: () => timedOut,
    cleanup: () => {
      clearTimeout(timer);
      signal?.removeEventListener('abort', onAbort);
    },
  };
}

async function requestOnce<T>(path: string, options: ApiRequestOptions): Promise<T> {
  const { body, retries: _r, retryDelayMs: _d, timeoutMs, sleep: _s, signal, ...init } = options;
  const isJsonBody = body !== undefined
    && body !== null
    && typeof body === 'object'
    && !(body instanceof FormData)
    && !(body instanceof Blob)
    && !(body instanceof ArrayBuffer)
    && !(body instanceof URLSearchParams);
  const combined = combineSignal(signal, timeoutMs);
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      signal: combined.signal ?? null,
      credentials: init.credentials ?? 'include',
      headers: withAcceptLanguage(
        {
          Accept: 'application/json',
          ...(isJsonBody ? { 'Content-Type': 'application/json' } : {}),
        },
        init.headers,
      ),
      body: body === undefined
        ? null
        : isJsonBody
          ? JSON.stringify(body)
          : (body as BodyInit),
    });
  } catch (error) {
    if (combined.timedOut()) {
      throw new ApiError(`Request timed out after ${timeoutMs}ms`, 0, 'timeout', 'timeout');
    }
    if (isAbortError(error)) throw error;
    throw new ApiError(
      error instanceof Error ? error.message : 'Network request failed',
      0,
      'network',
      'network',
    );
  } finally {
    combined.cleanup();
  }

  if (response.status === 204) return undefined as T;
  const payload = typeof response.json === 'function'
    ? await response.json().catch(() => undefined)
    : undefined;
  if (!response.ok) {
    const detail = payload?.detail;
    const message = typeof detail === 'string'
      ? detail
      : detail?.message || payload?.message || `Request failed (${response.status})`;
    throw new ApiError(message, response.status, detail?.code || payload?.code, 'http', detail ?? payload);
  }
  return payload as T;
}

export async function apiRequest<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const method = (options.method ?? 'GET').toUpperCase();
  assertOnlineForWrite(method, path);
  const maxRetries = options.retries ?? (method === 'GET' || method === 'HEAD' ? 2 : 0);
  const baseDelay = options.retryDelayMs ?? 300;
  const sleep = options.sleep ?? defaultSleep;
  let attempt = 0;
  for (;;) {
    try {
      return await requestOnce<T>(path, options);
    } catch (error) {
      const canRetry = IDEMPOTENT.has(method)
        && attempt < maxRetries
        && error instanceof ApiError
        && error.retryable
        && !options.signal?.aborted;
      if (!canRetry) throw error;
      attempt += 1;
      await sleep(baseDelay * 2 ** (attempt - 1) + Math.random() * 100);
    }
  }
}

const withMethod = (method: string) =>
  <T>(path: string, options: ApiRequestOptions = {}) => apiRequest<T>(path, { ...options, method });


export interface ApiFetchOptions extends RequestInit {
  /** Extra attempts on transient failures. Default 0: raw callers keep exact legacy semantics unless they opt in. */
  retries?: number;
  retryDelayMs?: number;
  timeoutMs?: number;
  sleep?: (ms: number) => Promise<void>;
}

/**
 * Raw-Response variant for call sites that need status/body semantics the
 * JSON client intentionally hides (409 conflict handling, blobs, streams
 * of non-JSON payloads). Same credentials/timeout/retry policy as `api`.
 * Prefer `api.get/post/...` for plain JSON endpoints.
 */
export async function apiFetch(path: string, options: ApiFetchOptions = {}): Promise<Response> {
  const { retries, retryDelayMs, timeoutMs, sleep, signal, ...init } = options;
  const method = (init.method ?? 'GET').toUpperCase();
  assertOnlineForWrite(method, path);
  const maxRetries = retries ?? 0;
  const baseDelay = retryDelayMs ?? 300;
  const doSleep = sleep ?? defaultSleep;
  let attempt = 0;
  for (;;) {
    const combined = combineSignal(signal, timeoutMs);
    try {
      const response = await fetch(path, {
        ...init,
        ...(combined.signal !== undefined ? { signal: combined.signal } : {}),
        credentials: init.credentials ?? 'include',
        headers: withAcceptLanguage({}, init.headers),
      });
      const transient = response.status === 408 || response.status === 429 || response.status >= 500;
      if (!transient || attempt >= maxRetries || signal?.aborted) return response;
    } catch (error) {
      if (combined.timedOut()) {
        if (attempt >= maxRetries) throw new ApiError(`Request timed out after ${timeoutMs}ms`, 0, 'timeout', 'timeout');
      } else if (isAbortError(error) || attempt >= maxRetries) {
        throw error;
      }
    } finally {
      combined.cleanup();
    }
    attempt += 1;
    await doSleep(baseDelay * 2 ** (attempt - 1) + Math.random() * 100);
  }
}

/** Unified JSON API client. Prefer this over direct `fetch` everywhere. */
export const api = {
  get: withMethod('GET'),
  post: withMethod('POST'),
  put: withMethod('PUT'),
  patch: withMethod('PATCH'),
  delete: withMethod('DELETE'),
  request: apiRequest,
};

export interface ApiPadSummary {
  id: string;
  owner_id: string;
  display_name: string;
  created_at: string | null;
  updated_at: string | null;
  sharing_policy: string;
  theme?: string | null;
  is_scratch: boolean;
  pad_type: string;
  tags: string[];
  folder?: string | null;
  thumbnail_url?: string | null;
  source_url?: string | null;
}

export interface ApiMe {
  id: string;
  username: string;
  email: string;
  email_verified: boolean;
  name?: string | null;
  given_name?: string | null;
  family_name?: string | null;
  roles: string[];
  last_selected_pad: string | null;
  folders: string[];
  pads: ApiPadSummary[];
}

export interface ApiPadContent {
  pad_id: string;
  pad_type: string;
  updated_at: string | null;
  data: Record<string, unknown>;
}

export interface ApiPadRead {
  pad: ApiPadSummary;
  content: ApiPadContent;
}

export interface ApiSearchResult {
  pad_id: string;
  pad_name: string;
  name_match: boolean;
  matches: Array<{ element_id: string; text: string; excerpt: string }>;
}

/** One hit inside an embedded PDF/DOCX attachment (#466). */
export interface ApiAttachmentSearchResult {
  pad_id: string;
  pad_name: string;
  attachment_name: string;
  mime: string;
  /** PDF page (1-based) or DOCX heading section: the citation anchor. */
  page: number | null;
  section: string | null;
  excerpt: string;
  source_pad_id: string;
}

/** Extractive sourced answer (#467): passages + clickable citations,
 * or an explicit "insufficient" when no readable source covers the
 * question. No generated prose: excerpts are the answer. */
export interface ApiSourcedAnswer {
  status: 'ok' | 'insufficient';
  query: string;
  terms: string[];
  citations: Array<{
    n: number;
    kind: 'pad' | 'attachment';
    pad_id: string;
    pad_name: string;
    attachment_name: string | null;
    page: number | null;
    section: string | null;
    excerpt: string;
    coverage: number;
  }>;
}

/** Extractive web-sourced answer (#508): explicit user-supplied URLs,
 * fetched server-side (SSRF-hardened), same insufficient/ok contract
 * as ApiSourcedAnswer. `sources` lists every URL actually consulted
 * (ok or not), independent of whether it produced a citation, so the
 * caller always has full provenance to persist. */
export interface ApiWebSourcedAnswer {
  status: 'ok' | 'insufficient';
  query: string;
  terms: string[];
  citations: Array<{
    n: number;
    kind: 'web';
    url: string;
    title: string;
    accessed_at: string;
    excerpt: string;
    coverage: number;
  }>;
  sources: Array<{
    url: string;
    title: string;
    accessed_at: string;
    status: 'ok' | 'error';
  }>;
}

export type ApiTokenScope =
  | 'me:read'
  | 'pads:read'
  | 'pads:write'
  | 'pads:share'
  | 'search:read'
  | 'capture:write';

export interface ApiToken {
  id: string;
  name: string;
  token_prefix: string;
  scopes: string[];
  created_at: string | null;
  expires_at: string;
  revoked_at: string | null;
  last_used_at: string | null;
  /** #262 daily ceilings; null/absent = unlimited. */
  daily_call_limit?: number | null;
  daily_write_limit?: number | null;
  daily_pad_limit?: number | null;
  /** #260: pad writes wait for human approval. */
  require_approval?: boolean;
  /** #275: delegation mandate link (depth 0 / null parent = root). */
  allow_delegation?: boolean;
  delegation_depth?: number;
  delegated_from_id?: string | null;
  calls_today?: number;
  writes_today?: number;
  pads_today?: number;
  budget_resets_at?: string | null;
}

export interface ApiTokenCreated extends ApiToken {
  /** Raw secret, returned exactly once by the creation endpoint. */
  token: string;
}

export interface ApiTokenCreateRequest {
  name: string;
  scopes: ApiTokenScope[];
  expires_in_days: number;
  daily_call_limit?: number | null;
  daily_write_limit?: number | null;
  daily_pad_limit?: number | null;
  require_approval?: boolean;
  allow_delegation?: boolean;
}

export interface ApiTokenDelegateRequest {
  name: string;
  scopes?: string[];
  expires_in_days?: number;
  allow_delegation?: boolean;
}

export interface ApiTokenBudgetsRequest {
  daily_call_limit?: number | null;
  daily_write_limit?: number | null;
  daily_pad_limit?: number | null;
}

export interface ApiCaptureRequest {
  source?: 'share-target';
  folder?: string;
  url?: string;
  text?: string;
  title?: string;
  tags?: string[];
}

export interface ApiCaptureResult {
  pad: ApiPadSummary;
  /** True when the server fetched/extracted the URL. */
  fetched: boolean;
}

export type ShareRole = 'viewer' | 'commenter' | 'editor' | 'admin';
export type PadRole = ShareRole | 'owner';

export interface ApiPadMember {
  id: string;
  pad_id: string | null;
  folder: string | null;
  user_id: string;
  username: string | null;
  email: string | null;
  name: string | null;
  role: PadRole;
  /** 'pad' = direct grant (per-pad override), 'folder' = inherited. */
  source: 'pad' | 'folder';
  expires_at: string | null;
  created_at: string | null;
}

export interface ApiShareLink {
  id: string;
  pad_id: string | null;
  folder: string | null;
  role: 'viewer' | 'commenter';
  expires_at: string | null;
  revoked_at: string | null;
  created_at: string | null;
}

export interface ApiShareLinkCreated extends ApiShareLink {
  /** Raw token, returned exactly once at creation. */
  token: string;
}

/** Effective role of the signed-in user on a pad (#63 my-role). */
export interface ApiMyRole {
  pad_id: string;
  role: PadRole | null;
}

/** Resolved guest share link (#63): role, pads, single-pad content. */
export interface ApiGuestResolve {
  role: 'viewer' | 'commenter';
  folder: string | null;
  pads: ApiPadSummary[];
  content: ApiPadContent | null;
}

export interface ApiGuestComment {
  id: string;
  pad_id: string;
  parent_id: string | null;
  author: { id: string | null; username: string; name: string; guest: boolean };
  body: string;
  deleted: boolean;
  anchor_id: string | null;
  anchor_label: string | null;
  anchor_quote: string | null;
  anchor_prefix: string | null;
  anchor_suffix: string | null;
  anchor_start: number | null;
  anchor_end: number | null;
  mentioned_user_ids: string[];
  resolved_at: string | null;
  resolved_by: string | null;
  edited_at: string | null;
  created_at: string | null;
  mine: boolean;
  replies: ApiGuestComment[];
}

export interface ApiGuestComments {
  threads: ApiGuestComment[];
  participants: [];
  can_comment: boolean;
  role: 'viewer' | 'commenter';
  current_user_id: null;
  open_count: number;
}

const v1 = '/api/v1';

export const apiV1 = {
  getMe: (options?: ApiRequestOptions) => api.get<ApiMe>(`${v1}/me`, options),
  // #62: optional workspace scope; null/absent = legacy unscoped read.
  listPads: (workspaceId?: string | null, options?: ApiRequestOptions) =>
    api.get<ApiPadSummary[]>(
      `${v1}/pads${workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ''}`,
      options,
    ),
  getPad: (padId: string, options?: ApiRequestOptions) =>
    api.get<ApiPadRead>(`${v1}/pads/${encodeURIComponent(padId)}`, options),
  getPadContent: (padId: string, options?: ApiRequestOptions) =>
    api.get<ApiPadContent>(`${v1}/pads/${encodeURIComponent(padId)}/content`, options),
  search: (query: string, limit = 50, workspaceId?: string | null, options?: ApiRequestOptions) =>
    api.get<ApiSearchResult[]>(
      `${v1}/search?q=${encodeURIComponent(query)}&limit=${limit}${workspaceId ? `&workspace_id=${encodeURIComponent(workspaceId)}` : ''}`,
      options,
    ),
  // Attachment text search (#466): session endpoint, same read
  // boundary as pad search, hits carry page/section citations.
  searchAttachments: (query: string, limit = 20, workspaceId?: string | null, options?: ApiRequestOptions) =>
    api.get<ApiAttachmentSearchResult[]>(
      `/api/pad/search/attachments?q=${encodeURIComponent(query)}&limit=${limit}${workspaceId ? `&workspace_id=${encodeURIComponent(workspaceId)}` : ''}`,
      options,
    ),
  // Sourced answer (#467): same read boundary as search; a failure
  // there must never block plain results, callers catch and hide it.
  searchAnswer: (query: string, workspaceId?: string | null, options?: ApiRequestOptions) =>
    api.get<ApiSourcedAnswer>(
      `/api/pad/search/answer?q=${encodeURIComponent(query)}${workspaceId ? `&workspace_id=${encodeURIComponent(workspaceId)}` : ''}`,
      options,
    ),
  // Zero-friction capture (bookmarklet page, share target). Session or a
  // capture:write token; pass an Idempotency-Key header to dedupe retries.
  capture: (body: ApiCaptureRequest, options?: ApiRequestOptions) =>
    api.post<ApiCaptureResult>(`${v1}/capture`, { ...options, body }),
  // Token management requires an interactive browser session server-side.
  listTokens: (options?: ApiRequestOptions) => api.get<ApiToken[]>(`${v1}/tokens`, options),
  createToken: (body: ApiTokenCreateRequest, options?: ApiRequestOptions) =>
    api.post<ApiTokenCreated>(`${v1}/tokens`, { ...options, body }),
  revokeToken: (tokenId: string, options?: ApiRequestOptions) =>
    api.delete<void>(`${v1}/tokens/${encodeURIComponent(tokenId)}`, options),
  // #262: edit daily ceilings (null = back to unlimited).
  updateTokenBudgets: (tokenId: string, body: ApiTokenBudgetsRequest, options?: ApiRequestOptions) =>
    api.patch<ApiToken>(`${v1}/tokens/${encodeURIComponent(tokenId)}/budgets`, { ...options, body }),
  // #260: toggle human-approval proposal mode.
  updateTokenApproval: (tokenId: string, requireApproval: boolean, options?: ApiRequestOptions) =>
    api.patch<ApiToken>(`${v1}/tokens/${encodeURIComponent(tokenId)}/approval`, { ...options, body: { require_approval: requireApproval } }),
  // #275: delegation opt-in + bounded delegate minting.
  updateTokenDelegation: (tokenId: string, allowDelegation: boolean, options?: ApiRequestOptions) =>
    api.patch<ApiToken>(`${v1}/tokens/${encodeURIComponent(tokenId)}/delegation`, { ...options, body: { allow_delegation: allowDelegation } }),
  delegateToken: (tokenId: string, body: ApiTokenDelegateRequest, options?: ApiRequestOptions) =>
    api.post<ApiTokenCreated>(`${v1}/tokens/${encodeURIComponent(tokenId)}/delegate`, { ...options, body }),
  // Fine-grained sharing (#63): pad/folder grants, expiry, guest links.
  listPadMembers: (padId: string, options?: ApiRequestOptions) =>
    api.get<ApiPadMember[]>(`${v1}/pads/${encodeURIComponent(padId)}/members`, options),
  upsertPadMember: (
    padId: string,
    userId: string,
    body: { user_id: string; role: ShareRole; expires_at: string | null },
    options?: ApiRequestOptions,
  ) => api.put<ApiPadMember>(
    `${v1}/pads/${encodeURIComponent(padId)}/members/${encodeURIComponent(userId)}`,
    { ...options, body },
  ),
  addPadMemberByIdentity: (
    padId: string,
    body: { identity: string; role: ShareRole; expires_at: string | null },
    options?: ApiRequestOptions,
  ) => api.post<ApiPadMember>(
    `${v1}/pads/${encodeURIComponent(padId)}/members/by-identity`,
    { ...options, body },
  ),
  removePadMember: (padId: string, userId: string, options?: ApiRequestOptions) =>
    api.delete<void>(
      `${v1}/pads/${encodeURIComponent(padId)}/members/${encodeURIComponent(userId)}`,
      options,
    ),
  // Folder endpoints take an optional ownerId: a folder admin managing
  // someone else's folder names that owner (#63); omitted = own folder.
  listFolderMembers: (folder: string, ownerId?: string, options?: ApiRequestOptions) =>
    api.get<ApiPadMember[]>(
      `${v1}/folders/${encodeURIComponent(folder)}/members${ownerId ? `?owner_id=${encodeURIComponent(ownerId)}` : ''}`,
      options,
    ),
  upsertFolderMember: (
    folder: string,
    userId: string,
    body: { user_id: string; role: ShareRole; expires_at: string | null },
    ownerId?: string,
    options?: ApiRequestOptions,
  ) => api.put<ApiPadMember>(
    `${v1}/folders/${encodeURIComponent(folder)}/members/${encodeURIComponent(userId)}${ownerId ? `?owner_id=${encodeURIComponent(ownerId)}` : ''}`,
    { ...options, body },
  ),
  addFolderMemberByIdentity: (
    folder: string,
    body: { identity: string; role: ShareRole; expires_at: string | null },
    ownerId?: string,
    options?: ApiRequestOptions,
  ) => api.post<ApiPadMember>(
    `${v1}/folders/${encodeURIComponent(folder)}/members/by-identity${ownerId ? `?owner_id=${encodeURIComponent(ownerId)}` : ''}`,
    { ...options, body },
  ),
  removeFolderMember: (folder: string, userId: string, ownerId?: string, options?: ApiRequestOptions) =>
    api.delete<void>(
      `${v1}/folders/${encodeURIComponent(folder)}/members/${encodeURIComponent(userId)}${ownerId ? `?owner_id=${encodeURIComponent(ownerId)}` : ''}`,
      options,
    ),
  listPadShareLinks: (padId: string, options?: ApiRequestOptions) =>
    api.get<ApiShareLink[]>(`${v1}/pads/${encodeURIComponent(padId)}/share-links`, options),
  createPadShareLink: (
    padId: string,
    body: { role: 'viewer' | 'commenter'; expires_at: string | null },
    options?: ApiRequestOptions,
  ) => api.post<ApiShareLinkCreated>(
    `${v1}/pads/${encodeURIComponent(padId)}/share-links`,
    { ...options, body },
  ),
  listFolderShareLinks: (folder: string, ownerId?: string, options?: ApiRequestOptions) =>
    api.get<ApiShareLink[]>(
      `${v1}/folders/${encodeURIComponent(folder)}/share-links${ownerId ? `?owner_id=${encodeURIComponent(ownerId)}` : ''}`,
      options,
    ),
  createFolderShareLink: (
    folder: string,
    body: { role: 'viewer' | 'commenter'; expires_at: string | null },
    ownerId?: string,
    options?: ApiRequestOptions,
  ) => api.post<ApiShareLinkCreated>(
    `${v1}/folders/${encodeURIComponent(folder)}/share-links${ownerId ? `?owner_id=${encodeURIComponent(ownerId)}` : ''}`,
    { ...options, body },
  ),
  revokeShareLink: (linkId: string, options?: ApiRequestOptions) =>
    api.delete<void>(`${v1}/share-links/${encodeURIComponent(linkId)}`, options),
  myPadRole: (padId: string, options?: ApiRequestOptions) =>
    api.get<ApiMyRole>(`${v1}/pads/${encodeURIComponent(padId)}/my-role`, options),
  // Guest share links (#63): the token travels in the X-Share-Token
  // header, never in a URL, and no account/session is involved.
  resolveShareLink: (token: string, padId?: string, options?: ApiRequestOptions) =>
    api.get<ApiGuestResolve>(
      `${v1}/share-links/resolve${padId ? `?pad_id=${encodeURIComponent(padId)}` : ''}`,
      { ...options, headers: { ...options?.headers, 'X-Share-Token': token } },
    ),
  guestComments: (token: string, padId: string, options?: ApiRequestOptions) =>
    api.get<ApiGuestComments>(
      `${v1}/share-links/comments?pad_id=${encodeURIComponent(padId)}`,
      { ...options, headers: { ...options?.headers, 'X-Share-Token': token } },
    ),
  createGuestComment: (
    token: string,
    body: { pad_id: string; body: string; guest_name: string; parent_id?: string | null },
    options?: ApiRequestOptions,
  ) => api.post<ApiGuestComment>(`${v1}/share-links/comments`, {
    ...options,
    headers: { ...options?.headers, 'X-Share-Token': token },
    body,
  }),
};
