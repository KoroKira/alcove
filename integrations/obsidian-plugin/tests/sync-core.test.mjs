// Unit tests for the pure sync logic. Run: npm test
// (esbuild compiles src/sync-core.ts to .test-build/ first, no Obsidian).
import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import {
  conflictPath,
  isSha256,
  normalizeBaseUrl,
  parseManifest,
  planSync,
  sanitizeRelativePath,
  sha256Hex,
  summarize,
  uniquePath,
  vaultPathFor,
} from "../.test-build/sync-core.mjs";

const h = (s) => sha256Hex(s);
const entry = (pad_id, content, path = `${pad_id}.md`) => ({
  pad_id,
  path,
  display_name: pad_id,
  folder: "",
  tags: [],
  content_hash: h(content),
  version: "2026-12-16T00:00:00+00:00",
  updated_at: "2026-12-16T00:00:00+00:00",
  size_bytes: content.length,
});
const suggested = (e) => vaultPathFor("Alcove", e.path);
const kinds = (plan) => plan.actions.map((a) => a.kind);

test("sha256Hex matches node:crypto (empty, unicode, multi-block)", () => {
  for (const s of [
    "",
    "abc",
    "# Titre\n\nVoir [[Roadmap]] et café ☕\n",
    "x".repeat(100_000),
    "ligne\r\navec CRLF\r\n",
  ]) {
    assert.equal(
      sha256Hex(s),
      createHash("sha256").update(s, "utf8").digest("hex"),
    );
  }
  assert.equal(
    sha256Hex("abc"),
    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
  );
});

test("normalizeBaseUrl adds https, keeps prefix, rejects junk/credentials", () => {
  assert.equal(
    normalizeBaseUrl("app-alcove.codicam.fr"),
    "https://app-alcove.codicam.fr",
  );
  assert.equal(
    normalizeBaseUrl("https://app-alcove.codicam.fr/"),
    "https://app-alcove.codicam.fr",
  );
  assert.equal(
    normalizeBaseUrl("http://127.0.0.1:18011/alcove/"),
    "http://127.0.0.1:18011/alcove",
  );
  assert.equal(normalizeBaseUrl(""), "");
  assert.equal(normalizeBaseUrl("ftp://example.com"), "");
  assert.equal(normalizeBaseUrl("https://user:pass@example.com"), "");
  assert.equal(normalizeBaseUrl("http://["), "");
});

test("sanitizeRelativePath blocks traversal and absolute paths", () => {
  assert.equal(sanitizeRelativePath("Projects/Launch notes.md"), "Projects/Launch notes.md");
  assert.equal(sanitizeRelativePath("../escape.md"), null);
  assert.equal(sanitizeRelativePath("a/../../escape.md"), null);
  assert.equal(sanitizeRelativePath("/etc/passwd"), null);
  assert.equal(sanitizeRelativePath("C:\\Windows\\x.md"), null);
  assert.equal(sanitizeRelativePath("a\\b.md"), "a/b.md");
  assert.equal(sanitizeRelativePath(""), null);
});

test("vaultPathFor applies prefix and forces .md", () => {
  assert.equal(vaultPathFor("Alcove", "Notes/Foo.md"), "Alcove/Notes/Foo.md");
  assert.equal(vaultPathFor("", "Foo"), "Foo.md");
  assert.equal(vaultPathFor("Alcove", "../Foo.md"), null);
  assert.equal(vaultPathFor("../evil", "Foo.md"), null);
});

test("conflictPath and uniquePath", () => {
  assert.equal(
    conflictPath("Alcove/Notes/Foo.md", "2026-12-16T05:00:00.000Z"),
    "Alcove/Notes/Foo (Alcove conflict 2026-12-16).md",
  );
  const taken = new Set(["Foo.md", "Foo 2.md"]);
  assert.equal(uniquePath("Foo.md", (c) => taken.has(c)), "Foo 3.md");
  assert.equal(uniquePath("Bar.md", (c) => taken.has(c)), "Bar.md");
  const takenBin = new Set(["a/photo.png"]);
  assert.equal(
    uniquePath("a/photo.png", (c) => takenBin.has(c)),
    "a/photo 2.png",
  );
});

test("parseManifest validates shape and hashes", () => {
  const ok = parseManifest({ pads: [entry("p1", "hello")] });
  assert.equal(ok.length, 1);
  assert.equal(ok[0].pad_id, "p1");
  assert.throws(() => parseManifest(null));
  assert.throws(() => parseManifest({}));
  assert.throws(() =>
    parseManifest({ pads: [{ pad_id: "x", path: "x.md", content_hash: "zz" }] }),
  );
  assert.ok(isSha256(h("x")));
  assert.ok(!isSha256("XYZ"));
});

test("planSync: new pad pulls, push-only reports needs-pull", () => {
  const e = entry("p1", "server");
  assert.deepEqual(kinds(planSync([e], {}, { p1: null }, suggested, "sync")), ["pull"]);
  assert.deepEqual(kinds(planSync([e], {}, { p1: null }, suggested, "push")), ["needs-pull"]);
});

test("planSync: untracked identical file is adopted, different one collides", () => {
  const e = entry("p1", "same");
  assert.deepEqual(
    kinds(planSync([e], {}, { p1: h("same") }, suggested, "sync")),
    ["adopt"],
  );
  assert.deepEqual(
    kinds(planSync([e], {}, { p1: h("other") }, suggested, "sync")),
    ["untracked-collision"],
  );
});

test("planSync: tracked noop / pull / push by hash comparison", () => {
  const base = h("base");
  const tracked = { p1: { path: "Alcove/p1.md", lastSyncedHash: base } };
  const same = entry("p1", "base");
  assert.deepEqual(kinds(planSync([same], tracked, { p1: base }, suggested, "sync")), ["noop"]);

  const serverMoved = entry("p1", "server v2");
  assert.deepEqual(
    kinds(planSync([serverMoved], tracked, { p1: base }, suggested, "sync")),
    ["pull"],
  );
  assert.deepEqual(
    kinds(planSync([serverMoved], tracked, { p1: base }, suggested, "push")),
    ["needs-pull"],
  );

  assert.deepEqual(
    kinds(planSync([same], tracked, { p1: h("local edit") }, suggested, "sync")),
    ["push"],
  );
  assert.deepEqual(
    kinds(planSync([same], tracked, { p1: h("local edit") }, suggested, "pull")),
    ["local-ahead"],
  );
});

test("planSync: both changed conflicts once, then pending", () => {
  const tracked = {
    p1: { path: "Alcove/p1.md", lastSyncedHash: h("base") },
  };
  const e = entry("p1", "server v2");
  assert.deepEqual(
    kinds(planSync([e], tracked, { p1: h("local v2") }, suggested, "sync")),
    ["conflict"],
  );
  const pending = {
    p1: {
      path: "Alcove/p1.md",
      lastSyncedHash: h("base"),
      pendingConflictServerHash: h("server v2"),
    },
  };
  assert.deepEqual(
    kinds(planSync([e], pending, { p1: h("merged") }, suggested, "sync")),
    ["conflict-pending"],
  );
  // Server moved again after the conflict copy: fresh conflict.
  const e3 = entry("p1", "server v3");
  assert.deepEqual(
    kinds(planSync([e3], pending, { p1: h("merged") }, suggested, "sync")),
    ["conflict"],
  );
});

test("planSync: converged edits adopt, missing local never deletes", () => {
  const tracked = { p1: { path: "Alcove/p1.md", lastSyncedHash: h("base") } };
  const e = entry("p1", "both wrote this");
  assert.deepEqual(
    kinds(planSync([e], tracked, { p1: h("both wrote this") }, suggested, "sync")),
    ["adopt"],
  );
  assert.deepEqual(
    kinds(planSync([e], tracked, { p1: null }, suggested, "sync")),
    ["missing-local"],
  );
  assert.deepEqual(
    kinds(planSync([e], tracked, { p1: null }, suggested, "pull")),
    ["pull"],
  );
});

test("planSync: orphans reported, unsafe hint never written", () => {
  const tracked = {
    gone: { path: "Alcove/gone.md", lastSyncedHash: h("x") },
  };
  const evil = entry("p2", "x", "../evil.md");
  const plan = planSync([evil], tracked, { p2: null }, suggested, "sync");
  assert.deepEqual(plan.orphans, ["gone"]);
  assert.deepEqual(kinds(plan), ["untracked-collision"]);
});

test("summarize counts every kind", () => {
  const e1 = entry("p1", "a");
  const e2 = entry("p2", "b");
  const plan = planSync([e1, e2], {}, { p1: null, p2: h("b") }, suggested, "sync");
  const counts = summarize(plan.actions);
  assert.equal(counts.pull, 1);
  assert.equal(counts.adopt, 1);
  assert.equal(counts.conflict, 0);
});

// --- attachments (lot 3) ----------------------------------------------------

import {
  MAX_ATTACHMENT_BYTES,
  attachmentFileName,
  base64ToBytes,
  blockingAttachmentWarnings,
  bytesToBase64,
  describeServerAttachmentWarning,
  embedAttachments,
  extractAttachments,
  findAttachmentRefs,
  resolveAttachmentPath,
  sha256Bytes,
} from "../.test-build/sync-core.mjs";

const PNG = new TextEncoder().encode("fake-png-bytes");
const PNG_B64 = Buffer.from(PNG).toString("base64");
const PNG_URI = `data:image/png;base64,${PNG_B64}`;
const PNG_SHA = createHash("sha256").update(PNG).digest("hex");

test("base64 codec is canonical and strict", () => {
  for (const bytes of [
    new Uint8Array([]),
    new Uint8Array([0]),
    new Uint8Array([0, 255, 128, 64, 32]),
    new Uint8Array(1000).map((_, i) => i % 256),
  ]) {
    assert.equal(bytesToBase64(bytes), Buffer.from(bytes).toString("base64"));
    assert.deepEqual(base64ToBytes(bytesToBase64(bytes)), bytes);
  }
  assert.equal(base64ToBytes("!!!"), null);
  assert.equal(base64ToBytes("abc"), null); // bad length/padding
  assert.equal(base64ToBytes("AB=="), null); // non-canonical trailing bits
  assert.equal(sha256Bytes(PNG), PNG_SHA);
});

test("attachmentFileName is hash-suffixed, typed and traversal-safe", () => {
  assert.equal(
    attachmentFileName("photo.png", "image/png", PNG_SHA),
    `photo-${PNG_SHA.slice(0, 12)}.png`,
  );
  assert.equal(
    attachmentFileName("../../etc/passwd.png", "image/png", PNG_SHA),
    `passwd-${PNG_SHA.slice(0, 12)}.png`,
  );
  assert.equal(
    attachmentFileName("evil.exe", "image/png", PNG_SHA),
    `evil.exe-${PNG_SHA.slice(0, 12)}.png`,
  );
  assert.equal(
    attachmentFileName("image", "image/jpeg", PNG_SHA),
    `image-${PNG_SHA.slice(0, 12)}.jpg`,
  );
  // Already-suffixed stem is not suffixed twice.
  const once = attachmentFileName("photo.png", "image/png", PNG_SHA);
  assert.equal(attachmentFileName(once, "image/png", PNG_SHA), once);
});

test("extractAttachments writes files and rewrites links, deduped", () => {
  const md = `# Note\n\n![photo.png](${PNG_URI})\n\nAgain ![photo.png](${PNG_URI})\n`;
  const out = extractAttachments(md, "Alcove/Notes/Foo.md", "attachments");
  assert.deepEqual(out.warnings, []);
  assert.equal(out.files.length, 1);
  assert.equal(
    out.files[0].path,
    `Alcove/Notes/attachments/photo-${PNG_SHA.slice(0, 12)}.png`,
  );
  assert.deepEqual(out.files[0].bytes, PNG);
  assert.ok(
    out.content.includes(
      `![photo.png](attachments/photo-${PNG_SHA.slice(0, 12)}.png)`,
    ),
  );
  assert.ok(!out.content.includes("data:"));
});

test("pull -> push round-trip is byte-identical (idempotent)", () => {
  const server =
    `# Note [[Roadmap]]\n\n![photo.png](${PNG_URI})\n\n` +
    `[doc.pdf](data:application/pdf;base64,${Buffer.from("%PDF").toString("base64")}#page=2)\n`;
  const pulled = extractAttachments(server, "Alcove/Foo.md", "attachments");
  assert.deepEqual(pulled.warnings, []);
  const resolved = new Map();
  for (const ref of findAttachmentRefs(pulled.content)) {
    const file = pulled.files.find((f) =>
      ref.href.endsWith(f.path.split("/").pop()),
    );
    resolved.set(ref.href, { status: "ok", path: file.path, bytes: file.bytes });
  }
  const pushed = embedAttachments(pulled.content, resolved);
  assert.deepEqual(pushed.warnings, []);
  assert.equal(pushed.content, server);
  assert.equal(sha256Hex(pushed.content), sha256Hex(server));
});

test("extractAttachments keeps unsupported/malformed/oversized inline", () => {
  const svg = `data:image/svg+xml;base64,${Buffer.from("<svg/>").toString("base64")}`;
  const big = `data:image/png;base64,${Buffer.alloc(MAX_ATTACHMENT_BYTES + 1).toString("base64")}`;
  const md = `![icon](${svg})\n![broken](data:image/png;base64,!!!)\n![big.png](${big})\n`;
  const out = extractAttachments(md, "Foo.md", "attachments");
  assert.equal(out.content, md); // verbatim, nothing dropped
  assert.equal(out.files.length, 0);
  assert.deepEqual(
    out.warnings.map((w) => w.code),
    ["unsupported-inline", "malformed-inline", "oversized-inline"],
  );
});

test("extractAttachments rejects a traversing attachment folder", () => {
  const out = extractAttachments(`![photo.png](${PNG_URI})`, "Foo.md", "../evil");
  assert.equal(out.warnings.length, 1);
  assert.ok(out.files[0].path.startsWith("attachments/"));
  assert.ok(!out.files[0].path.includes(".."));
});

test("findAttachmentRefs sees wikilinks and markdown, ignores notes/web", () => {
  const md = [
    "![[photo.png]]",
    "[[doc.pdf|Le doc]]",
    "![alt](attachments/pic%20one.jpg)",
    "[[Roadmap]] and [[Roadmap#Section]]",
    "[web](https://example.com/photo.png)",
    "[note](Other.md)",
    `![inline](${PNG_URI})`,
  ].join("\n");
  const refs = findAttachmentRefs(md);
  assert.deepEqual(
    refs.map((r) => [r.kind, r.href, r.bang]),
    [
      ["wikilink", "photo.png", true],
      ["wikilink", "doc.pdf", false],
      ["markdown", "attachments/pic one.jpg", true],
    ],
  );
});

test("resolveAttachmentPath: relative, root, unique basename, no escape", () => {
  const vault = [
    "Alcove/Notes/attachments/photo.png",
    "Alcove/attachments/photo.png",
    "Docs/doc.pdf",
    "a/same.png",
    "b/same.png",
  ];
  assert.deepEqual(
    resolveAttachmentPath("Alcove/Notes/Foo.md", "attachments/photo.png", vault),
    { status: "ok", path: "Alcove/Notes/attachments/photo.png" },
  );
  assert.deepEqual(
    resolveAttachmentPath("Alcove/Notes/Foo.md", "../attachments/photo.png", vault),
    { status: "ok", path: "Alcove/attachments/photo.png" },
  );
  assert.deepEqual(
    resolveAttachmentPath("Alcove/Notes/Foo.md", "doc.pdf", vault),
    { status: "ok", path: "Docs/doc.pdf" },
  );
  assert.deepEqual(
    resolveAttachmentPath("Foo.md", "same.png", vault),
    { status: "ambiguous" },
  );
  assert.deepEqual(
    resolveAttachmentPath("Foo.md", "missing.png", vault),
    { status: "missing" },
  );
  assert.deepEqual(
    resolveAttachmentPath("Foo.md", "../../etc/passwd.png", vault),
    { status: "missing" },
  );
});

test("embedAttachments embeds wikilinks and markdown refs", () => {
  const resolved = new Map([
    ["photo.png", { status: "ok", path: "attachments/photo.png", bytes: PNG }],
    ["doc.pdf", { status: "ok", path: "doc.pdf", bytes: new TextEncoder().encode("%PDF") }],
  ]);
  const out = embedAttachments("![[photo.png]]\n[[doc.pdf|Le doc]]\n", resolved);
  assert.deepEqual(out.warnings, []);
  assert.ok(out.content.includes(`![photo.png](${PNG_URI})`));
  assert.ok(out.content.includes("[Le doc](data:application/pdf;base64,"));
  assert.equal(out.embedded.length, 2);
});

test("embedAttachments warns and keeps the link when it cannot embed", () => {
  const md = [
    "![gone](attachments/gone.png)",
    "![amb](same.png)",
    "![icon](icon.svg)",
    "![big](big.png)",
  ].join("\n");
  const resolved = new Map([
    ["attachments/gone.png", { status: "missing" }],
    ["same.png", { status: "ambiguous" }],
    ["big.png", {
      status: "ok",
      path: "big.png",
      bytes: new Uint8Array(MAX_ATTACHMENT_BYTES + 1),
    }],
  ]);
  const out = embedAttachments(md, resolved);
  assert.equal(out.content, md); // every link kept verbatim
  assert.deepEqual(
    out.warnings.map((w) => w.code),
    ["missing", "ambiguous", "unsupported", "oversized"],
  );
});

test("embedAttachments warns on inline data URIs the backend would reject", () => {
  const svg = `data:image/svg+xml;base64,${Buffer.from("<svg/>").toString("base64")}`;
  const md = `![icon](${svg})\n![photo.png](${PNG_URI})\n`;
  const out = embedAttachments(md, new Map());
  assert.equal(out.content, md);
  assert.deepEqual(out.warnings.map((w) => w.code), ["unsupported-inline"]);
  // Already on the server verbatim -> grandfathered, push not blocked.
  assert.deepEqual(blockingAttachmentWarnings(out.warnings, md), []);
  assert.equal(blockingAttachmentWarnings(out.warnings, "other").length, 1);
});

test("parseManifest carries the attachment inventory", () => {
  const e = {
    ...entry("p1", "hello"),
    attachments: [{
      name: "photo.png", mime: "image/png", size_bytes: 3,
      sha256: PNG_SHA, occurrences: 2,
    }],
    attachment_warnings: ["unsupported_mime:image/svg+xml"],
  };
  const parsed = parseManifest({ pads: [e] });
  assert.equal(parsed[0].attachments[0].name, "photo.png");
  assert.equal(parsed[0].attachments[0].occurrences, 2);
  assert.deepEqual(parsed[0].attachment_warnings, [
    "unsupported_mime:image/svg+xml",
  ]);
  // Old server without the fields still parses.
  const old = parseManifest({ pads: [entry("p2", "hi")] });
  assert.deepEqual(old[0].attachments, []);
  assert.deepEqual(old[0].attachment_warnings, []);
  assert.ok(describeServerAttachmentWarning("unsupported_mime:image/svg+xml")
    .includes("image/svg+xml"));
});

test("extract/embed preserve titles, spaces and same-folder mode", () => {
  const server = `![my photo.png](${PNG_URI} "Légende")\n`;
  const pulled = extractAttachments(server, "Notes/Foo.md", "");
  assert.deepEqual(pulled.warnings, []);
  assert.equal(
    pulled.files[0].path,
    `Notes/my photo-${PNG_SHA.slice(0, 12)}.png`,
  );
  assert.ok(pulled.content.includes("%20"));
  assert.ok(pulled.content.includes('"Légende"'));
  const refs = findAttachmentRefs(pulled.content);
  assert.equal(refs.length, 1);
  const resolved = new Map([
    [refs[0].href, { status: "ok", path: pulled.files[0].path, bytes: PNG }],
  ]);
  const pushed = embedAttachments(pulled.content, resolved);
  assert.deepEqual(pushed.warnings, []);
  assert.equal(pushed.content, server);
});
