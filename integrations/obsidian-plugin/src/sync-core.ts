// Pure sync logic for the Alcove Obsidian plugin (issue #64, lot 2).
//
// No Obsidian imports here: everything in this file is unit-tested with
// `node --test` (see tests/sync-core.test.mjs). The normative protocol
// is docs/OBSIDIAN_SYNC.md in the Alcove repo: identity is pad_id,
// content_hash (SHA-256 of the exact Markdown bytes) decides whether
// content moved, and a conflict is never resolved by overwriting.

export interface ManifestEntry {
  pad_id: string;
  path: string;
  display_name: string;
  folder: string;
  tags: string[];
  content_hash: string;
  version: string;
  updated_at: string;
  size_bytes: number;
}

/** Local state kept per pad, keyed by pad_id in the plugin data. */
export interface TrackedPad {
  /** Vault-relative path this pad is mapped to. */
  path: string;
  /** content_hash at the last successful sync of this pad. */
  lastSyncedHash: string;
  /**
   * Server hash for which a conflict copy has already been written.
   * Prevents writing a new copy on every sync while the user merges.
   */
  pendingConflictServerHash?: string;
}

export type SyncMode = "pull" | "push" | "sync";

export type ActionKind =
  | "noop" // local == base == server
  | "adopt" // local == server but base differs: just record the base
  | "pull" // download server content over the (unchanged/missing) file
  | "push" // upload local content with base_hash = lastSyncedHash
  | "conflict" // both sides changed: write a conflict copy, touch nothing
  | "conflict-pending" // conflict already reported for this server hash
  | "untracked-collision" // a local file sits on the suggested path, differs
  | "missing-local" // tracked file deleted locally: report, never delete server
  | "needs-pull" // push-only run, server moved: report
  | "local-ahead"; // pull-only run, local moved: report

export interface PlannedAction {
  kind: ActionKind;
  entry: ManifestEntry;
  localPath: string;
}

export interface SyncPlan {
  actions: PlannedAction[];
  /** Tracked pad_ids absent from the manifest (trashed/deleted server-side). */
  orphans: string[];
}

const SHA256_RE = /^[0-9a-f]{64}$/;

export function isSha256(value: unknown): value is string {
  return typeof value === "string" && SHA256_RE.test(value);
}

/**
 * Normalize the user-entered Alcove base URL. Adds https:// when the
 * scheme is missing, keeps an optional path prefix (reverse-proxy
 * subpath installs), strips trailing slashes. Returns "" when invalid.
 * Credentials in the URL are rejected: the token goes in the header.
 */
export function normalizeBaseUrl(input: string): string {
  const raw = (input ?? "").trim();
  if (!raw) return "";
  const withScheme = /^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(raw)
    ? raw
    : `https://${raw}`;
  let url: URL;
  try {
    url = new URL(withScheme);
  } catch {
    return "";
  }
  if (url.protocol !== "https:" && url.protocol !== "http:") return "";
  if (url.username || url.password) return "";
  if (!url.hostname) return "";
  const path = url.pathname.replace(/\/+$/, "");
  return `${url.protocol}//${url.host}${path}`;
}

/**
 * Sanitize a vault-relative path coming from the manifest or from
 * settings. The server already sanitizes its path hint; this is
 * defense in depth so a hostile/buggy server can never make the
 * plugin write outside the vault. Returns null when unsafe.
 */
export function sanitizeRelativePath(input: string): string | null {
  if (typeof input !== "string") return null;
  const cleaned = input.replace(/\\/g, "/").trim();
  if (!cleaned || cleaned.startsWith("/") || /^[a-zA-Z]:/.test(cleaned)) {
    return null;
  }
  const segments = cleaned.split("/").filter((s) => s !== "" && s !== ".");
  if (segments.length === 0) return null;
  if (segments.some((s) => s === "..")) return null;
  return segments.join("/");
}

/** Vault path for a manifest entry: optional prefix folder + hint path. */
export function vaultPathFor(
  prefixFolder: string,
  manifestPath: string,
): string | null {
  const rel = sanitizeRelativePath(manifestPath);
  if (!rel) return null;
  const prefix = prefixFolder.trim()
    ? sanitizeRelativePath(prefixFolder)
    : "";
  if (prefix === null) return null;
  const joined = prefix ? `${prefix}/${rel}` : rel;
  return joined.toLowerCase().endsWith(".md") ? joined : `${joined}.md`;
}

/** "Notes/Foo.md" -> "Notes/Foo (Alcove conflict 2026-12-16).md" */
export function conflictPath(path: string, dateIso: string): string {
  const day = dateIso.slice(0, 10);
  if (path.toLowerCase().endsWith(".md")) {
    return `${path.slice(0, -3)} (Alcove conflict ${day}).md`;
  }
  return `${path} (Alcove conflict ${day}).md`;
}

/** First free variant of `path`: "Foo.md", "Foo 2.md", "Foo 3.md", ... */
export function uniquePath(
  path: string,
  exists: (candidate: string) => boolean,
): string {
  if (!exists(path)) return path;
  const dot = path.toLowerCase().endsWith(".md") ? path.length - 3 : -1;
  const stem = dot >= 0 ? path.slice(0, dot) : path;
  const ext = dot >= 0 ? path.slice(dot) : "";
  for (let n = 2; ; n++) {
    const candidate = `${stem} ${n}${ext}`;
    if (!exists(candidate)) return candidate;
  }
}

/** Validate the manifest payload shape; throws Error with a plain message. */
export function parseManifest(payload: unknown): ManifestEntry[] {
  if (typeof payload !== "object" || payload === null) {
    throw new Error("Manifest Alcove illisible (réponse non JSON).");
  }
  const pads = (payload as { pads?: unknown }).pads;
  if (!Array.isArray(pads)) {
    throw new Error("Manifest Alcove illisible (champ pads absent).");
  }
  const entries: ManifestEntry[] = [];
  for (const raw of pads) {
    const e = raw as Partial<ManifestEntry>;
    if (
      typeof e.pad_id !== "string" ||
      !e.pad_id ||
      typeof e.path !== "string" ||
      !isSha256(e.content_hash)
    ) {
      throw new Error("Manifest Alcove illisible (entrée invalide).");
    }
    entries.push({
      pad_id: e.pad_id,
      path: e.path,
      display_name: typeof e.display_name === "string" ? e.display_name : "",
      folder: typeof e.folder === "string" ? e.folder : "",
      tags: Array.isArray(e.tags)
        ? e.tags.filter((t): t is string => typeof t === "string")
        : [],
      content_hash: e.content_hash,
      version: typeof e.version === "string" ? e.version : "",
      updated_at: typeof e.updated_at === "string" ? e.updated_at : "",
      size_bytes: typeof e.size_bytes === "number" ? e.size_bytes : 0,
    });
  }
  return entries;
}

/**
 * Decide what to do for every manifest entry. `localHashByPadId` holds
 * the SHA-256 of the mapped local file, or null when the file is
 * missing. `suggestedPath` maps an untracked entry to its vault path
 * (null when the hint path is unsafe; such entries are reported as
 * untracked collisions on their raw hint so nothing is written).
 */
export function planSync(
  entries: ManifestEntry[],
  tracked: Record<string, TrackedPad>,
  localHashByPadId: Record<string, string | null>,
  suggestedPath: (entry: ManifestEntry) => string | null,
  mode: SyncMode,
): SyncPlan {
  const actions: PlannedAction[] = [];
  const seen = new Set<string>();

  for (const entry of entries) {
    seen.add(entry.pad_id);
    const state = tracked[entry.pad_id];
    const localHash = localHashByPadId[entry.pad_id] ?? null;
    const serverHash = entry.content_hash;

    if (!state) {
      const localPath = suggestedPath(entry);
      if (localPath === null) {
        actions.push({ kind: "untracked-collision", entry, localPath: entry.path });
      } else if (localHash === null) {
        actions.push({
          kind: mode === "push" ? "needs-pull" : "pull",
          entry,
          localPath,
        });
      } else if (localHash === serverHash) {
        actions.push({ kind: "adopt", entry, localPath });
      } else {
        // A file we do not track already sits there with other content.
        // Never overwrite it; the user renames/merges, then re-syncs.
        actions.push({ kind: "untracked-collision", entry, localPath });
      }
      continue;
    }

    const localPath = state.path;
    if (localHash === null) {
      // Deleted locally. Deletions never propagate in this lot: a
      // pull recreates the file explicitly, sync/push only report.
      actions.push({
        kind: mode === "pull" ? "pull" : "missing-local",
        entry,
        localPath,
      });
      continue;
    }
    if (localHash === serverHash) {
      actions.push({
        kind: state.lastSyncedHash === serverHash ? "noop" : "adopt",
        entry,
        localPath,
      });
      continue;
    }
    const localChanged = localHash !== state.lastSyncedHash;
    const serverChanged = serverHash !== state.lastSyncedHash;
    if (localChanged && serverChanged) {
      actions.push({
        kind:
          state.pendingConflictServerHash === serverHash
            ? "conflict-pending"
            : "conflict",
        entry,
        localPath,
      });
    } else if (serverChanged) {
      actions.push({
        kind: mode === "push" ? "needs-pull" : "pull",
        entry,
        localPath,
      });
    } else {
      // localChanged only (the equal cases returned above).
      actions.push({
        kind: mode === "pull" ? "local-ahead" : "push",
        entry,
        localPath,
      });
    }
  }

  const orphans = Object.keys(tracked).filter((id) => !seen.has(id));
  return { actions, orphans };
}

export function summarize(actions: PlannedAction[]): Record<ActionKind, number> {
  const counts = {
    noop: 0,
    adopt: 0,
    pull: 0,
    push: 0,
    conflict: 0,
    "conflict-pending": 0,
    "untracked-collision": 0,
    "missing-local": 0,
    "needs-pull": 0,
    "local-ahead": 0,
  } satisfies Record<ActionKind, number>;
  for (const action of actions) counts[action.kind]++;
  return counts;
}

// ---------------------------------------------------------------------------
// SHA-256 (pure JS, FIPS 180-4). crypto.subtle is not guaranteed in
// every Obsidian webview context, and hashing must match the server's
// hashlib.sha256 of the exact UTF-8 bytes, so the plugin carries its
// own implementation. Covered by known-answer tests.
// ---------------------------------------------------------------------------

const K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
  0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
  0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
  0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
  0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
  0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
  0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
  0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
  0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);

export function sha256Hex(text: string): string {
  const bytes = new TextEncoder().encode(text);
  const bitLength = bytes.length * 8;
  const paddedLength = (((bytes.length + 9 + 63) // 0x80 + 8-byte length
    / 64) | 0) * 64;
  const msg = new Uint8Array(paddedLength);
  msg.set(bytes);
  msg[bytes.length] = 0x80;
  const view = new DataView(msg.buffer);
  // 64-bit big-endian bit length (notes are far below 2^32 bits, but
  // write the high word correctly anyway).
  view.setUint32(paddedLength - 4, bitLength >>> 0);
  view.setUint32(paddedLength - 8, Math.floor(bitLength / 0x100000000));

  let h0 = 0x6a09e667, h1 = 0xbb67ae85, h2 = 0x3c6ef372, h3 = 0xa54ff53a;
  let h4 = 0x510e527f, h5 = 0x9b05688c, h6 = 0x1f83d9ab, h7 = 0x5be0cd19;
  const w = new Uint32Array(64);
  const rotr = (x: number, n: number) => (x >>> n) | (x << (32 - n));

  for (let block = 0; block < paddedLength; block += 64) {
    for (let i = 0; i < 16; i++) {
      w[i] = view.getUint32(block + i * 4);
    }
    for (let i = 16; i < 64; i++) {
      const w15 = w[i - 15]!, w2 = w[i - 2]!;
      const s0 = rotr(w15, 7) ^ rotr(w15, 18) ^ (w15 >>> 3);
      const s1 = rotr(w2, 17) ^ rotr(w2, 19) ^ (w2 >>> 10);
      w[i] = (w[i - 16]! + s0 + w[i - 7]! + s1) | 0;
    }
    let a = h0, b = h1, c = h2, d = h3, e = h4, f = h5, g = h6, h = h7;
    for (let i = 0; i < 64; i++) {
      const s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      const ch = (e & f) ^ (~e & g);
      const temp1 = (h + s1 + ch + K[i]! + w[i]!) | 0;
      const s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (s0 + maj) | 0;
      h = g; g = f; f = e; e = (d + temp1) | 0;
      d = c; c = b; b = a; a = (temp1 + temp2) | 0;
    }
    h0 = (h0 + a) | 0; h1 = (h1 + b) | 0; h2 = (h2 + c) | 0;
    h3 = (h3 + d) | 0; h4 = (h4 + e) | 0; h5 = (h5 + f) | 0;
    h6 = (h6 + g) | 0; h7 = (h7 + h) | 0;
  }

  return [h0, h1, h2, h3, h4, h5, h6, h7]
    .map((x) => (x >>> 0).toString(16).padStart(8, "0"))
    .join("");
}
