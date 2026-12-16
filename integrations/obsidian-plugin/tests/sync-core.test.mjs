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
