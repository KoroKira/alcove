// Pure sync logic for the Alcove Obsidian plugin (issue #64, lots 2-3).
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
  /** Embedded data-URI attachments inventory (lot 3, metadata only). */
  attachments: AttachmentInfo[];
  /** Backend warning codes for attachments that cannot sync as files. */
  attachment_warnings: string[];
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
  const slash = path.lastIndexOf("/");
  const dot = path.lastIndexOf(".");
  const hasExt = dot > slash + 1;
  const stem = hasExt ? path.slice(0, dot) : path;
  const ext = hasExt ? path.slice(dot) : "";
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
      attachments: Array.isArray(e.attachments)
        ? e.attachments.filter(
            (a): a is AttachmentInfo =>
              typeof a === "object" &&
              a !== null &&
              typeof (a as AttachmentInfo).name === "string" &&
              typeof (a as AttachmentInfo).mime === "string" &&
              typeof (a as AttachmentInfo).size_bytes === "number" &&
              isSha256((a as AttachmentInfo).sha256),
          ).map((a) => ({
            name: a.name,
            mime: a.mime,
            size_bytes: a.size_bytes,
            sha256: a.sha256,
            occurrences:
              typeof a.occurrences === "number" ? a.occurrences : 1,
          }))
        : [],
      attachment_warnings: Array.isArray(e.attachment_warnings)
        ? e.attachment_warnings.filter(
            (w): w is string => typeof w === "string",
          )
        : [],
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
  return sha256Bytes(new TextEncoder().encode(text));
}

export function sha256Bytes(bytes: Uint8Array): string {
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

// ---------------------------------------------------------------------------
// Attachments (issue #64, lot 3).
//
// Alcove has no file-storage upload endpoint: a document pad's
// attachments live inline in the Markdown as base64 `data:` URIs
// (paste-image and the vault importer embed that way). That inline
// form is the canonical server form, and `content_hash` covers it.
// The vault form is real files plus ordinary links. The plugin
// transforms at the boundary:
//
//   pull:  extractAttachments()  data URI  -> vault file + link
//   push:  embedAttachments()    vault file + link -> data URI
//
// Hashing/planning always uses the canonical (embedded) form, so a
// note with attachments is a noop when nothing moved, an attachment
// file edited locally is a local change, and a server-side attachment
// change is a pull. Bounds mirror the importer and the backend
// (application/obsidian_sync.py): 1.4 MB decoded per attachment,
// canonical content under 1.9 M chars, the exact MIME set the
// Markdown sanitizer renders (no SVG/HTML). Anything past a bound or
// unresolvable keeps its original link verbatim and produces a
// warning; it is never dropped, truncated or guessed.
// ---------------------------------------------------------------------------

/** Decoded bytes per attachment (importer + backend bound). */
export const MAX_ATTACHMENT_BYTES = 1_400_000;
/** Canonical (embedded) Markdown length the plugin will push. */
export const MAX_CANONICAL_CONTENT_CHARS = 1_900_000;

/** Extension -> MIME, the set the importer embeds / sanitizer renders. */
export const ATTACHMENT_MIME: Record<string, string> = {
  png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg",
  gif: "image/gif", webp: "image/webp", avif: "image/avif",
  bmp: "image/bmp", pdf: "application/pdf", mp3: "audio/mpeg",
  wav: "audio/wav", ogg: "audio/ogg", mp4: "video/mp4",
  webm: "video/webm",
};

const MIME_TO_EXT: Record<string, string> = {
  "image/png": "png", "image/jpeg": "jpg", "image/gif": "gif",
  "image/webp": "webp", "image/avif": "avif", "image/bmp": "bmp",
  "application/pdf": "pdf", "audio/mpeg": "mp3", "audio/wav": "wav",
  "audio/ogg": "ogg", "video/mp4": "mp4", "video/webm": "webm",
};

export function attachmentMime(name: string): string | undefined {
  const ext = name.split(".").pop()?.toLowerCase() ?? "";
  return ATTACHMENT_MIME[ext];
}

export interface AttachmentInfo {
  name: string;
  mime: string;
  size_bytes: number;
  sha256: string;
  occurrences: number;
}

export type AttachmentWarningCode =
  | "missing" // referenced vault file not found
  | "ambiguous" // several vault files share the referenced basename
  | "oversized" // vault file over MAX_ATTACHMENT_BYTES
  | "unsupported" // referenced file type Alcove cannot embed (svg, zip…)
  | "note-full" // embedding would exceed the canonical content bound
  | "unsupported-inline" // data URI in the note with an unsupported MIME
  | "malformed-inline" // data URI that is not canonical base64
  | "oversized-inline" // embedded data URI over the per-file bound
  | "collision"; // extraction target exists with different bytes

export interface AttachmentWarning {
  code: AttachmentWarningCode;
  message: string;
  /**
   * The verbatim link as it appears in the vault Markdown. A push is
   * blocked while a warning's link is not already present verbatim in
   * the server content: pushing would replace embedded bytes (or a
   * working reference) with a reference Alcove cannot resolve.
   */
  link: string;
}

/** Warnings that must block a push given the current server content. */
export function blockingAttachmentWarnings(
  warnings: AttachmentWarning[],
  serverContent: string,
): AttachmentWarning[] {
  return warnings.filter((w) => !serverContent.includes(w.link));
}

/** Human (French) rendering of a backend attachment warning code. */
export function describeServerAttachmentWarning(code: string): string {
  const [kind, rest] = [code.split(":")[0], code.slice(code.indexOf(":") + 1)];
  switch (kind) {
    case "unsupported_mime":
      return `pièce jointe intégrée non prise en charge (${rest}), conservée telle quelle dans le pad`;
    case "unsupported_encoding":
      return `pièce jointe intégrée non base64 (${rest}), conservée telle quelle dans le pad`;
    case "malformed_data_uri":
      return `pièce jointe intégrée illisible (${rest}), conservée telle quelle dans le pad`;
    case "oversized_attachment":
      return `pièce jointe intégrée trop volumineuse (${rest}), conservée en ligne dans la note`;
    case "too_many_attachments":
      return `trop de pièces jointes intégrées (${rest})`;
    default:
      return code;
  }
}

// -- base64 (pure, canonical) ----------------------------------------------

const B64_ALPHABET =
  "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

export function bytesToBase64(bytes: Uint8Array): string {
  let out = "";
  for (let i = 0; i < bytes.length; i += 3) {
    const a = bytes[i]!;
    const b = bytes[i + 1];
    const c = bytes[i + 2];
    out += B64_ALPHABET[a >> 2];
    out += B64_ALPHABET[((a & 3) << 4) | ((b ?? 0) >> 4)];
    out += b === undefined ? "=" : B64_ALPHABET[((b & 15) << 2) | ((c ?? 0) >> 6)];
    out += c === undefined ? "=" : B64_ALPHABET[c & 63];
  }
  return out;
}

/** Strict canonical base64 decode; null when malformed/non-canonical. */
export function base64ToBytes(payload: string): Uint8Array | null {
  if (payload.length % 4 !== 0) return null;
  if (!/^[A-Za-z0-9+/]*={0,2}$/.test(payload)) return null;
  const padding = payload.endsWith("==") ? 2 : payload.endsWith("=") ? 1 : 0;
  const bytes = new Uint8Array((payload.length / 4) * 3 - padding);
  let pos = 0;
  for (let i = 0; i < payload.length; i += 4) {
    const values = [0, 1, 2, 3].map((j) => {
      const ch = payload[i + j]!;
      return ch === "=" ? 0 : B64_ALPHABET.indexOf(ch);
    });
    const triple =
      (values[0]! << 18) | (values[1]! << 12) | (values[2]! << 6) | values[3]!;
    if (pos < bytes.length) bytes[pos++] = (triple >> 16) & 0xff;
    if (pos < bytes.length) bytes[pos++] = (triple >> 8) & 0xff;
    if (pos < bytes.length) bytes[pos++] = triple & 0xff;
  }
  // Canonical form only: re-encoding must reproduce the payload, so a
  // round-trip through the vault can never change the canonical bytes.
  return bytesToBase64(bytes) === payload ? bytes : null;
}

// -- file naming -------------------------------------------------------------

function safeSegment(raw: string, fallback: string): string {
  const cleaned = raw
    .replace(/[/\\<>:"|?*\x00-\x1f]/g, "-")
    .replace(/\s+/g, " ")
    .replace(/^[. ]+|[. ]+$/g, "");
  return cleaned || fallback;
}

/**
 * Vault file name for an extracted attachment: sanitized label stem,
 * content-hash suffix, extension forced from the MIME type. The hash
 * suffix makes extraction idempotent and collision-free (two
 * different `image.png` pastes are two files; the same bytes always
 * land on the same path), and the name can never traverse or smuggle
 * a different type.
 */
export function attachmentFileName(
  label: string,
  mime: string,
  sha256: string,
): string {
  const ext = MIME_TO_EXT[mime] ?? "bin";
  const base = (label || "").replace(/\\/g, "/").split("/").pop()!.trim();
  let stem = base;
  const dot = base.lastIndexOf(".");
  if (dot > 0) {
    const suffix = base.slice(dot + 1).toLowerCase();
    if (ATTACHMENT_MIME[suffix]) stem = base.slice(0, dot);
  }
  stem = safeSegment(stem, "attachment");
  const short = sha256.slice(0, 12);
  if (!stem.toLowerCase().endsWith(`-${short}`)) stem = `${stem}-${short}`;
  return `${stem}.${ext}`;
}

// -- pull: server Markdown -> vault Markdown + files -------------------------

export interface ExtractedFile {
  /** Vault-relative path the bytes belong at. */
  path: string;
  bytes: Uint8Array;
  sha256: string;
  mime: string;
}

export interface ExtractionResult {
  content: string;
  files: ExtractedFile[];
  warnings: AttachmentWarning[];
}

const MD_DATA_LINK_RE =
  /(!?)\[([^\]]*)\]\(\s*(data:[^)\s]+?)(?:\s+"([^"]*)")?\s*\)/g;

function encodePathForLink(path: string): string {
  return path.split("/").map(encodeURIComponent).join("/");
}

/**
 * Extract supported embedded attachments to vault files.
 * `attachmentFolder` is relative to the note's folder ("" = same
 * folder); an unsafe folder falls back to "attachments" with a
 * warning. Unsupported/malformed/oversized data URIs stay verbatim
 * in the content with a warning, so pull -> push stays idempotent.
 */
export function extractAttachments(
  markdown: string,
  notePath: string,
  attachmentFolder: string,
): ExtractionResult {
  const warnings: AttachmentWarning[] = [];
  let folder = attachmentFolder.trim()
    ? sanitizeRelativePath(attachmentFolder)
    : "";
  if (folder === null) {
    warnings.push({
      code: "unsupported",
      message:
        `dossier de pièces jointes invalide « ${attachmentFolder} », ` +
        `repli sur « attachments »`,
      link: "",
    });
    folder = "attachments";
  }
  const noteDir = notePath.includes("/")
    ? notePath.slice(0, notePath.lastIndexOf("/"))
    : "";
  const targetDir = [noteDir, folder].filter(Boolean).join("/");

  const filesByPath = new Map<string, ExtractedFile>();
  const content = markdown.replace(
    MD_DATA_LINK_RE,
    (whole, bang: string, label: string, uri: string, title?: string) => {
      const hashAt = uri.indexOf("#");
      const body = hashAt >= 0 ? uri.slice(0, hashAt) : uri;
      const fragment = hashAt >= 0 ? uri.slice(hashAt) : "";
      const match = /^data:([^;,]*)(;base64)?,([\s\S]*)$/i.exec(body);
      const mime = (match?.[1] ?? "").toLowerCase();
      if (!MIME_TO_EXT[mime]) {
        warnings.push({
          code: "unsupported-inline",
          message: `pièce jointe intégrée non prise en charge (${mime || "type inconnu"}), conservée en ligne dans la note`,
          link: whole,
        });
        return whole;
      }
      if (!match?.[2]) {
        warnings.push({
          code: "unsupported-inline",
          message: `pièce jointe intégrée non base64 (${mime}), conservée en ligne dans la note`,
          link: whole,
        });
        return whole;
      }
      const bytes = base64ToBytes(match[3]!);
      if (bytes === null) {
        warnings.push({
          code: "malformed-inline",
          message: `pièce jointe intégrée illisible (${mime}), conservée en ligne dans la note`,
          link: whole,
        });
        return whole;
      }
      if (bytes.length > MAX_ATTACHMENT_BYTES) {
        warnings.push({
          code: "oversized-inline",
          message:
            `pièce jointe intégrée trop volumineuse ` +
            `(${(bytes.length / 1_000_000).toFixed(1)} Mo, maximum ` +
            `${(MAX_ATTACHMENT_BYTES / 1_000_000).toFixed(1)} Mo), ` +
            `conservée en ligne dans la note`,
          link: whole,
        });
        return whole;
      }
      const sha256 = sha256Bytes(bytes);
      let name = attachmentFileName(label, mime, sha256);
      let path = targetDir ? `${targetDir}/${name}` : name;
      const existing = filesByPath.get(path);
      if (existing && existing.sha256 !== sha256) {
        // 12-hex prefix collision between different bytes: widen.
        name = name.replace(`-${sha256.slice(0, 12)}.`, `-${sha256}.`);
        path = targetDir ? `${targetDir}/${name}` : name;
      }
      if (!filesByPath.has(path)) {
        filesByPath.set(path, { path, bytes, sha256, mime });
      }
      const linkPath = folder ? `${folder}/${name}` : name;
      const titlePart = title ? ` "${title}"` : "";
      return `${bang}[${label}](${encodePathForLink(linkPath)}${fragment}${titlePart})`;
    },
  );
  return { content, files: [...filesByPath.values()], warnings };
}

// -- push: vault Markdown + files -> canonical server Markdown ---------------

export interface AttachmentRef {
  whole: string;
  /** Decoded href/target as written (fragment stripped). */
  href: string;
  fragment: string;
  label: string;
  bang: boolean;
  kind: "markdown" | "wikilink";
}

const WIKILINK_RE = /(!?)\[\[([^\]]+)\]\]/g;
const MD_LINK_RE = /(!?)\[([^\]]*)\]\(([^)\s]+)(?:\s+"([^"]*)")?\)/g;

function refExtension(href: string): string {
  const base = href.split("/").pop() ?? "";
  const dot = base.lastIndexOf(".");
  return dot > 0 ? base.slice(dot + 1).toLowerCase() : "";
}

/** True for hrefs that are never attachment files (notes, web, anchors). */
function isNonAttachmentHref(href: string): boolean {
  if (!href || href.startsWith("#") || href.startsWith("//")) return true;
  if (/^[a-z][a-z0-9+.-]*:/i.test(href)) return true; // http:, data:, mailto:
  const ext = refExtension(href);
  return ext === "" || ext === "md" || ext === "csv" || ext === "html" || ext === "htm";
}

/**
 * Attachment references in vault Markdown: Markdown image/links and
 * Obsidian wikilink embeds/links pointing at a file (supported or
 * not; unsupported ones are reported by embedAttachments, note links
 * and external URLs are not refs at all).
 */
export function findAttachmentRefs(markdown: string): AttachmentRef[] {
  const refs: AttachmentRef[] = [];
  for (const match of markdown.matchAll(WIKILINK_RE)) {
    const [rawTarget, ...labelParts] = (match[2] ?? "").split("|");
    const target = (rawTarget ?? "").trim();
    const [path, ...fragmentParts] = target.split("#");
    if (!path || isNonAttachmentHref(path)) continue;
    refs.push({
      whole: match[0],
      href: path,
      fragment: fragmentParts.length ? `#${fragmentParts.join("#")}` : "",
      label: labelParts.join("|").trim(),
      bang: match[1] === "!",
      kind: "wikilink",
    });
  }
  for (const match of markdown.matchAll(MD_LINK_RE)) {
    let href = match[3] ?? "";
    try {
      href = decodeURIComponent(href);
    } catch {
      // keep raw href
    }
    const [path, ...fragmentParts] = href.split("#");
    if (!path || isNonAttachmentHref(path)) continue;
    refs.push({
      whole: match[0],
      href: path,
      fragment: fragmentParts.length ? `#${fragmentParts.join("#")}` : "",
      label: match[2] ?? "",
      bang: match[1] === "!",
      kind: "markdown",
    });
  }
  return refs;
}

/**
 * Resolve an attachment href against the vault file list, Obsidian
 * style: relative to the note, then vault root, then a unique
 * basename. `..` may climb inside the vault but never escape it.
 */
export function resolveAttachmentPath(
  notePath: string,
  href: string,
  vaultPaths: string[],
): { status: "ok"; path: string } | { status: "missing" } | { status: "ambiguous" } {
  const byLower = new Map<string, string[]>();
  const byBasename = new Map<string, string[]>();
  for (const path of vaultPaths) {
    const lower = path.toLowerCase();
    byLower.set(lower, [...(byLower.get(lower) ?? []), path]);
    const base = lower.split("/").pop()!;
    byBasename.set(base, [...(byBasename.get(base) ?? []), path]);
  }
  const normalize = (parts: string[]): string | null => {
    const out: string[] = [];
    for (const part of parts) {
      if (!part || part === ".") continue;
      if (part === "..") {
        if (out.length === 0) return null; // would escape the vault
        out.pop();
      } else {
        out.push(part);
      }
    }
    return out.join("/");
  };
  const noteDir = notePath.includes("/")
    ? notePath.slice(0, notePath.lastIndexOf("/")).split("/")
    : [];
  const candidates = [
    href.startsWith("/") ? null : normalize([...noteDir, ...href.split("/")]),
    normalize(href.replace(/^\//, "").split("/")),
  ].filter((c): c is string => Boolean(c));
  for (const candidate of candidates) {
    const hits = byLower.get(candidate.toLowerCase()) ?? [];
    if (hits.length === 1) return { status: "ok", path: hits[0]! };
    if (hits.length > 1) return { status: "ambiguous" };
  }
  const base = (href.split("/").pop() ?? "").toLowerCase();
  const matches = byBasename.get(base) ?? [];
  if (matches.length === 1) return { status: "ok", path: matches[0]! };
  return matches.length > 1 ? { status: "ambiguous" } : { status: "missing" };
}

export type ResolvedAttachment =
  | { status: "ok"; path: string; bytes: Uint8Array }
  | { status: "missing" }
  | { status: "ambiguous" };

export interface EmbedResult {
  content: string;
  warnings: AttachmentWarning[];
  embedded: { path: string; sha256: string; sizeBytes: number }[];
}

/**
 * Embed referenced vault files as data URIs (canonical form).
 * `resolved` is keyed by ref href (see findAttachmentRefs); the
 * caller reads the files. Unresolvable, unsupported or oversized
 * references keep their original link and warn. Inline data URIs
 * already in the note pass through, with a warning when the backend
 * would reject them as new (unsupported/malformed/oversized).
 */
export function embedAttachments(
  markdown: string,
  resolved: Map<string, ResolvedAttachment>,
): EmbedResult {
  const warnings: AttachmentWarning[] = [];
  const warned = new Set<string>();
  const warn = (warning: AttachmentWarning) => {
    const key = `${warning.code}:${warning.link}`;
    if (!warned.has(key)) {
      warned.add(key);
      warnings.push(warning);
    }
  };
  const embedded = new Map<string, { path: string; sha256: string; sizeBytes: number }>();
  let projectedLength = markdown.length;

  const embedRef = (
    whole: string,
    href: string,
    fragment: string,
    label: string,
    bang: boolean,
    title?: string,
  ): string => {
    const mime = attachmentMime(href);
    const filename = href.split("/").pop() || href;
    if (!mime) {
      warn({
        code: "unsupported",
        message: `pièce jointe non prise en charge : ${filename} (lien conservé)`,
        link: whole,
      });
      return whole;
    }
    const target = resolved.get(href);
    if (!target || target.status !== "ok") {
      warn({
        code: target?.status === "ambiguous" ? "ambiguous" : "missing",
        message:
          target?.status === "ambiguous"
            ? `pièce jointe ambiguë (plusieurs fichiers du même nom) : ${filename} (lien conservé)`
            : `pièce jointe introuvable : ${filename} (lien conservé)`,
        link: whole,
      });
      return whole;
    }
    if (target.bytes.length > MAX_ATTACHMENT_BYTES) {
      warn({
        code: "oversized",
        message:
          `pièce jointe trop volumineuse : ${filename} ` +
          `(${(target.bytes.length / 1_000_000).toFixed(1)} Mo, maximum ` +
          `${(MAX_ATTACHMENT_BYTES / 1_000_000).toFixed(1)} Mo, lien conservé)`,
        link: whole,
      });
      return whole;
    }
    const safeLabel = (label.trim() || filename).replace(/[\[\]]/g, "");
    const titlePart = title ? ` "${title}"` : "";
    const text =
      `${bang ? "!" : ""}[${safeLabel}]` +
      `(data:${mime};base64,${bytesToBase64(target.bytes)}${fragment}${titlePart})`;
    if (projectedLength + (text.length - whole.length) > MAX_CANONICAL_CONTENT_CHARS) {
      warn({
        code: "note-full",
        message: `pièce jointe non intégrée (note pleine) : ${filename} (lien conservé)`,
        link: whole,
      });
      return whole;
    }
    projectedLength += text.length - whole.length;
    const sha256 = sha256Bytes(target.bytes);
    embedded.set(`${target.path}:${sha256}`, {
      path: target.path,
      sha256,
      sizeBytes: target.bytes.length,
    });
    return text;
  };

  // Wikilinks first (they contain brackets the Markdown pass would
  // otherwise misread), then Markdown links. The Markdown pass also
  // sees the data URIs just produced and inline ones already present:
  // those are validated for warnings but never rewritten.
  let result = markdown.replace(WIKILINK_RE, (whole, bangMark: string, inner: string) => {
    const [rawTarget, ...labelParts] = inner.split("|");
    const target = (rawTarget ?? "").trim();
    const [path, ...fragmentParts] = target.split("#");
    if (!path || isNonAttachmentHref(path)) return whole;
    return embedRef(
      whole,
      path,
      fragmentParts.length ? `#${fragmentParts.join("#")}` : "",
      labelParts.join("|").trim(),
      bangMark === "!",
    );
  });
  result = result.replace(
    MD_LINK_RE,
    (whole, bangMark: string, label: string, rawHref: string, title?: string) => {
      if (/^data:/i.test(rawHref)) {
        const body = rawHref.split("#")[0]!;
        const match = /^data:([^;,]*)(;base64)?,([\s\S]*)$/i.exec(body);
        const mime = (match?.[1] ?? "").toLowerCase();
        if (!MIME_TO_EXT[mime] || !match?.[2]) {
          warn({
            code: "unsupported-inline",
            message: `pièce jointe intégrée non prise en charge (${mime || "type inconnu"}), conservée telle quelle`,
            link: whole,
          });
        } else {
          const bytes = base64ToBytes(match[3]!);
          if (bytes === null) {
            warn({
              code: "malformed-inline",
              message: `pièce jointe intégrée illisible (${mime}), conservée telle quelle`,
              link: whole,
            });
          } else if (bytes.length > MAX_ATTACHMENT_BYTES) {
            warn({
              code: "oversized-inline",
              message: `pièce jointe intégrée trop volumineuse (${(bytes.length / 1_000_000).toFixed(1)} Mo), conservée telle quelle`,
              link: whole,
            });
          }
        }
        return whole;
      }
      let href = rawHref;
      try {
        href = decodeURIComponent(rawHref);
      } catch {
        // keep raw href
      }
      const [path, ...fragmentParts] = href.split("#");
      if (!path || isNonAttachmentHref(path)) return whole;
      return embedRef(
        whole,
        path,
        fragmentParts.length ? `#${fragmentParts.join("#")}` : "",
        label,
        bangMark === "!",
        title,
      );
    },
  );
  return { content: result, warnings, embedded: [...embedded.values()] };
}
