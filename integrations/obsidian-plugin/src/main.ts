// Alcove Sync: Obsidian plugin client for the Alcove sync API
// (issue #64, lots 2-3). Protocol: docs/OBSIDIAN_SYNC.md in the Alcove
// repo. Rules that shape this file:
//  - identity is pad_id; vault paths are a local mapping, kept in state
//  - content_hash decides what moved; conflicts are never overwritten,
//    the server version lands in a "(Alcove conflict <date>)" copy and
//    the local file stays untouched until the user merges and pushes
//    explicitly (resolve command)
//  - the API token lives in the plugin settings (data.json in the
//    vault), is only sent as an Authorization header, and is never
//    logged or included in notices/reports
//  - deletions/renames do not propagate; they are reported
//  - attachments (lot 3): canonical server form is a base64 data URI
//    inline in the Markdown, vault form is a real file + link. The
//    plugin extracts on pull and re-embeds before hashing/pushing, so
//    content_hash always covers the canonical form. A push whose
//    attachment references cannot be embedded (missing/ambiguous/
//    oversized/unsupported) is blocked with a report instead of
//    replacing embedded bytes with an unresolvable reference, unless
//    that exact reference is already what the server holds

import {
  App,
  Modal,
  Notice,
  Plugin,
  PluginSettingTab,
  Setting,
  TFile,
  normalizePath,
  requestUrl,
} from "obsidian";
import {
  AttachmentWarning,
  EmbedResult,
  ExtractedFile,
  ManifestEntry,
  PlannedAction,
  ResolvedAttachment,
  SyncMode,
  TrackedPad,
  blockingAttachmentWarnings,
  conflictPath,
  embedAttachments,
  extractAttachments,
  findAttachmentRefs,
  normalizeBaseUrl,
  parseManifest,
  planSync,
  resolveAttachmentPath,
  sha256Bytes,
  sha256Hex,
  summarize,
  uniquePath,
  vaultPathFor,
} from "./sync-core";

interface AlcoveSettings {
  baseUrl: string;
  /** Folder for extracted attachments, relative to each note. */
  attachmentFolder: string;
  token: string;
  prefixFolder: string;
}

interface PluginData {
  settings: AlcoveSettings;
  tracked: Record<string, TrackedPad>;
}

const DEFAULT_DATA: PluginData = {
  settings: {
    baseUrl: "",
    token: "",
    prefixFolder: "Alcove",
    attachmentFolder: "attachments",
  },
  tracked: {},
};

class ApiError extends Error {
  status: number;
  code: string;
  details: Record<string, unknown>;
  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> = {},
  ) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export default class AlcoveSyncPlugin extends Plugin {
  data: PluginData = structuredClone(DEFAULT_DATA);
  private syncing = false;
  private statusEl: HTMLElement | null = null;

  async onload(): Promise<void> {
    await this.loadPluginData();
    this.addSettingTab(new AlcoveSettingTab(this.app, this));
    this.statusEl = this.addStatusBarItem();
    this.setStatus("Alcove : prêt");

    this.addCommand({
      id: "alcove-sync",
      name: "Synchroniser (pull + push)",
      callback: () => void this.run("sync"),
    });
    this.addCommand({
      id: "alcove-pull",
      name: "Pull depuis Alcove",
      callback: () => void this.run("pull"),
    });
    this.addCommand({
      id: "alcove-push",
      name: "Push vers Alcove",
      callback: () => void this.run("push"),
    });
    this.addCommand({
      id: "alcove-resolve-conflict",
      name: "Conflit résolu : pousser le fichier actif (fusion manuelle)",
      callback: () => void this.resolveActiveFile(),
    });
    this.addCommand({
      id: "alcove-test-connection",
      name: "Tester la connexion",
      callback: () => void this.testConnection(),
    });
    this.addRibbonIcon("refresh-cw", "Alcove : synchroniser", () =>
      void this.run("sync"),
    );
  }

  onunload(): void {
    // Nothing to tear down: no timers, no listeners outside commands.
  }

  private setStatus(text: string): void {
    this.statusEl?.setText(text);
  }

  private async loadPluginData(): Promise<void> {
    const raw = (await this.loadData()) as Partial<PluginData> | null;
    this.data = {
      settings: { ...DEFAULT_DATA.settings, ...(raw?.settings ?? {}) },
      tracked:
        raw?.tracked && typeof raw.tracked === "object" ? raw.tracked : {},
    };
  }

  async savePluginData(): Promise<void> {
    await this.saveData(this.data);
  }

  // -- API ---------------------------------------------------------------

  private apiBase(): string {
    const base = normalizeBaseUrl(this.data.settings.baseUrl);
    if (!base) {
      throw new Error(
        "URL Alcove manquante ou invalide (Réglages → Alcove Sync).",
      );
    }
    if (!this.data.settings.token.trim()) {
      throw new Error(
        "Token API manquant (Réglages → Alcove Sync). Crée un token " +
          "scopé pads:read + pads:write dans Alcove, Settings → API tokens.",
      );
    }
    return base;
  }

  private async api(
    method: "GET" | "PUT",
    path: string,
    body?: unknown,
  ): Promise<unknown> {
    const base = this.apiBase();
    let response;
    try {
      response = await requestUrl({
        url: `${base}${path}`,
        method,
        headers: {
          Authorization: `Bearer ${this.data.settings.token.trim()}`,
          "Content-Type": "application/json",
        },
        body: body === undefined ? undefined : JSON.stringify(body),
        throw: false,
      });
    } catch {
      // Network-level failure: never echo the request (it carries the token).
      throw new Error(`Alcove injoignable (${base}).`);
    }
    if (response.status >= 200 && response.status < 300) {
      return response.json as unknown;
    }
    const detail = (response.json as { detail?: unknown } | null)?.detail as
      | { code?: string; message?: string; details?: Record<string, unknown> }
      | string
      | undefined;
    if (typeof detail === "object" && detail !== null) {
      throw new ApiError(
        response.status,
        detail.code ?? "error",
        detail.message ?? `Erreur Alcove ${response.status}`,
        detail.details ?? {},
      );
    }
    throw new ApiError(
      response.status,
      "error",
      `Erreur Alcove ${response.status}`,
    );
  }

  private async fetchManifest(): Promise<ManifestEntry[]> {
    return parseManifest(await this.api("GET", "/api/v1/sync/obsidian/manifest"));
  }

  private async fetchPadContent(padId: string): Promise<string> {
    const payload = (await this.api(
      "GET",
      `/api/v1/sync/obsidian/pads/${encodeURIComponent(padId)}`,
    )) as { content?: unknown };
    if (typeof payload.content !== "string") {
      throw new Error("Réponse Alcove illisible (content absent).");
    }
    return payload.content;
  }

  /**
   * Vault Markdown -> canonical server Markdown: referenced attachment
   * files are embedded as data URIs. Unresolvable/oversized/
   * unsupported references keep their link and warn (sync-core).
   */
  private async canonicalize(
    notePath: string,
    markdown: string,
  ): Promise<EmbedResult> {
    const refs = findAttachmentRefs(markdown);
    const resolved = new Map<string, ResolvedAttachment>();
    if (refs.length > 0) {
      const vaultPaths = this.app.vault.getFiles().map((f) => f.path);
      const bytesByPath = new Map<string, Uint8Array>();
      for (const ref of refs) {
        if (resolved.has(ref.href)) continue;
        const target = resolveAttachmentPath(notePath, ref.href, vaultPaths);
        if (target.status !== "ok") {
          resolved.set(ref.href, target);
          continue;
        }
        let bytes = bytesByPath.get(target.path);
        if (!bytes) {
          const file = this.fileAt(target.path);
          bytes = file
            ? new Uint8Array(await this.app.vault.readBinary(file))
            : new Uint8Array();
          bytesByPath.set(target.path, bytes);
        }
        resolved.set(ref.href, { status: "ok", path: target.path, bytes });
      }
    }
    return embedAttachments(markdown, resolved);
  }

  /**
   * Write extracted attachment files, never overwriting different
   * bytes: an existing file with the same hash is kept, a different
   * one (user edited the extracted file in place) forces a numbered
   * variant and the note link is rewritten to it. Returns the note
   * content adjusted for any variant, plus report lines.
   */
  private async writeAttachmentFiles(
    files: ExtractedFile[],
    content: string,
    issues: string[],
  ): Promise<string> {
    let adjusted = content;
    for (const file of files) {
      const existing = this.fileAt(file.path);
      if (existing) {
        const current = new Uint8Array(
          await this.app.vault.readBinary(existing),
        );
        if (sha256Bytes(current) === file.sha256) continue;
        const variant = uniquePath(file.path, (c) => this.fileAt(c) !== null);
        await this.ensureFolderFor(variant);
        await this.app.vault.createBinary(
          normalizePath(variant),
          file.bytes.buffer.slice(
            file.bytes.byteOffset,
            file.bytes.byteOffset + file.bytes.byteLength,
          ) as ArrayBuffer,
        );
        const name = file.path.split("/").pop()!;
        const variantName = variant.split("/").pop()!;
        adjusted = adjusted
          .split(encodeURIComponent(name))
          .join(encodeURIComponent(variantName));
        issues.push(
          `${file.path} : fichier existant avec un autre contenu, ` +
            `pièce jointe Alcove écrite dans « ${variant} », rien écrasé.`,
        );
        continue;
      }
      await this.ensureFolderFor(file.path);
      await this.app.vault.createBinary(
        normalizePath(file.path),
        file.bytes.buffer.slice(
          file.bytes.byteOffset,
          file.bytes.byteOffset + file.bytes.byteLength,
        ) as ArrayBuffer,
      );
    }
    return adjusted;
  }

  /**
   * Server Markdown -> vault Markdown: extract attachments to files
   * (written before the note, so links never dangle), collect the
   * extraction warnings as report lines.
   */
  private async materialize(
    serverContent: string,
    notePath: string,
    issues: string[],
  ): Promise<string> {
    const extraction = extractAttachments(
      serverContent,
      notePath,
      this.data.settings.attachmentFolder,
    );
    for (const warning of extraction.warnings) {
      issues.push(`${notePath} : ${warning.message}.`);
    }
    return this.writeAttachmentFiles(extraction.files, extraction.content, issues);
  }

  /** Returns the new server content_hash. Throws ApiError 409 on conflict. */
  private async pushPad(
    padId: string,
    content: string,
    baseHash: string,
  ): Promise<string> {
    const payload = (await this.api(
      "PUT",
      `/api/v1/sync/obsidian/pads/${encodeURIComponent(padId)}`,
      { content, base_hash: baseHash },
    )) as { content_hash?: unknown };
    if (typeof payload.content_hash !== "string") {
      throw new Error("Réponse Alcove illisible (content_hash absent).");
    }
    return payload.content_hash;
  }

  // -- Vault helpers -----------------------------------------------------

  private fileAt(path: string): TFile | null {
    const file = this.app.vault.getAbstractFileByPath(normalizePath(path));
    return file instanceof TFile ? file : null;
  }

  private async ensureFolderFor(path: string): Promise<void> {
    const parts = normalizePath(path).split("/").slice(0, -1);
    let current = "";
    for (const part of parts) {
      current = current ? `${current}/${part}` : part;
      if (!this.app.vault.getAbstractFileByPath(current)) {
        await this.app.vault.createFolder(current);
      }
    }
  }

  private async writeVaultFile(path: string, content: string): Promise<void> {
    const normalized = normalizePath(path);
    await this.ensureFolderFor(normalized);
    const existing = this.fileAt(normalized);
    if (existing) {
      await this.app.vault.modify(existing, content);
    } else {
      await this.app.vault.create(normalized, content);
    }
  }

  /**
   * Write the server version next to the local file, untouched.
   * Returns the conflict-copy path.
   */
  private async writeConflictCopy(
    localPath: string,
    serverContent: string,
  ): Promise<string> {
    const wanted = conflictPath(localPath, new Date().toISOString());
    const target = uniquePath(wanted, (c) => this.fileAt(c) !== null);
    await this.writeVaultFile(target, serverContent);
    return target;
  }

  // -- Sync --------------------------------------------------------------

  async testConnection(): Promise<void> {
    try {
      const entries = await this.fetchManifest();
      const attachments = entries.reduce(
        (total, entry) => total + entry.attachments.length,
        0,
      );
      new Notice(
        `Alcove OK : ${entries.length} pad(s) document synchronisable(s), ` +
          `${attachments} pièce(s) jointe(s) intégrée(s).`,
      );
    } catch (error) {
      new Notice(`Alcove : ${errorMessage(error)}`, 8000);
    }
  }

  async run(mode: SyncMode): Promise<void> {
    if (this.syncing) {
      new Notice("Alcove : une synchronisation est déjà en cours.");
      return;
    }
    this.syncing = true;
    this.setStatus("Alcove : synchronisation…");
    const issues: string[] = [];
    try {
      const entries = await this.fetchManifest();
      const prefix = this.data.settings.prefixFolder;

      // Hash the mapped local files (tracked path, else suggested
      // path) in canonical form: attachment files embedded as data
      // URIs, exactly what the server hashes. The canonical result is
      // kept so push reuses it instead of re-reading the vault.
      const localHashByPadId: Record<string, string | null> = {};
      const localByPadId: Record<
        string,
        { content: string; canonical: EmbedResult }
      > = {};
      for (const entry of entries) {
        const path =
          this.data.tracked[entry.pad_id]?.path ??
          vaultPathFor(prefix, entry.path);
        const file = path ? this.fileAt(path) : null;
        if (file && path) {
          const content = await this.app.vault.read(file);
          const canonical = await this.canonicalize(path, content);
          localByPadId[entry.pad_id] = { content, canonical };
          localHashByPadId[entry.pad_id] = sha256Hex(canonical.content);
        } else {
          localHashByPadId[entry.pad_id] = null;
        }
      }

      const plan = planSync(
        entries,
        this.data.tracked,
        localHashByPadId,
        (entry) => vaultPathFor(prefix, entry.path),
        mode,
      );
      const counts = summarize(plan.actions);
      let pulled = 0;
      let pushed = 0;
      let conflicts = 0;

      for (const action of plan.actions) {
        try {
          const outcome = await this.execute(
            action,
            localByPadId[action.entry.pad_id],
            issues,
          );
          if (outcome === "pulled") pulled++;
          if (outcome === "pushed") pushed++;
          if (outcome === "conflict") conflicts++;
          if (outcome.startsWith("issue:")) {
            issues.push(outcome.slice("issue:".length));
          }
        } catch (error) {
          issues.push(
            `${action.localPath} : ${errorMessage(error)}`,
          );
        }
      }
      for (const padId of plan.orphans) {
        const tracked = this.data.tracked[padId];
        issues.push(
          `${tracked?.path ?? padId} : pad absent du manifest Alcove (corbeille ou ` +
            `suppression côté serveur). Fichier local conservé, rien n'est supprimé.`,
        );
      }

      await this.savePluginData();
      const summary =
        `Alcove ${mode} : ${pulled} pull, ${pushed} push, ` +
        `${counts.noop + counts.adopt} à jour` +
        (conflicts ? `, ${conflicts} conflit(s)` : "") +
        (issues.length ? `, ${issues.length} point(s) à voir` : "") +
        ".";
      new Notice(summary, issues.length || conflicts ? 10000 : 5000);
      this.setStatus(
        `Alcove : ${new Date().toLocaleTimeString()} · ${pulled}↓ ${pushed}↑` +
          (conflicts ? ` · ${conflicts} conflit(s)` : ""),
      );
      if (issues.length) {
        await this.writeReport(mode, issues);
      }
    } catch (error) {
      new Notice(`Alcove : ${errorMessage(error)}`, 8000);
      this.setStatus("Alcove : échec (voir notification)");
    } finally {
      this.syncing = false;
    }
  }

  /** Execute one planned action; returns a short outcome tag. */
  private async execute(
    action: PlannedAction,
    local: { content: string; canonical: EmbedResult } | undefined,
    issues: string[],
  ): Promise<string> {
    const { entry, localPath } = action;
    const warnIssues = (warnings: AttachmentWarning[]) => {
      for (const warning of warnings) {
        issues.push(`${localPath} : ${warning.message}.`);
      }
    };
    switch (action.kind) {
      case "noop":
      case "adopt": {
        if (action.kind === "adopt") {
          this.data.tracked[entry.pad_id] = {
            path: localPath,
            lastSyncedHash: entry.content_hash,
          };
        }
        if (local) {
          warnIssues(local.canonical.warnings);
          // Upgrade a pre-lot-3 vault file (attachments inline as data
          // URIs) to real files. Canonical content is unchanged, so
          // this is not a sync change, just the vault form catching up.
          const extraction = extractAttachments(
            local.content,
            localPath,
            this.data.settings.attachmentFolder,
          );
          warnIssues(extraction.warnings.filter((w) => w.link === ""));
          if (extraction.files.length > 0) {
            const adjusted = await this.writeAttachmentFiles(
              extraction.files,
              extraction.content,
              issues,
            );
            await this.writeVaultFile(localPath, adjusted);
            issues.push(
              `${localPath} : ${extraction.files.length} pièce(s) ` +
                `jointe(s) extraite(s) en fichier(s) dans le vault.`,
            );
          }
        }
        return "noop";
      }
      case "pull": {
        const serverContent = await this.fetchPadContent(entry.pad_id);
        const content = await this.materialize(serverContent, localPath, issues);
        await this.writeVaultFile(localPath, content);
        this.data.tracked[entry.pad_id] = {
          path: localPath,
          lastSyncedHash: entry.content_hash,
        };
        return "pulled";
      }
      case "push": {
        if (!local) return `issue:${localPath} : fichier disparu avant push.`;
        const warnings = local.canonical.warnings;
        if (warnings.length > 0) {
          // Never replace embedded bytes (or a working reference)
          // with a reference Alcove cannot resolve: block the push
          // unless the server already holds that exact reference
          // (pre-existing broken/oversized link, grandfathered).
          const serverContent = await this.fetchPadContent(entry.pad_id);
          const blocking = blockingAttachmentWarnings(warnings, serverContent);
          if (blocking.length > 0) {
            warnIssues(blocking);
            return (
              `issue:${localPath} : push bloqué, pièce(s) jointe(s) non ` +
              `intégrable(s) ci-dessus. Rien n'a été poussé pour ne pas ` +
              `perdre les octets côté Alcove ; corrige puis relance.`
            );
          }
        }
        warnIssues(warnings);
        const baseHash = this.data.tracked[entry.pad_id]!.lastSyncedHash;
        try {
          const newHash = await this.pushPad(
            entry.pad_id,
            local.canonical.content,
            baseHash,
          );
          this.data.tracked[entry.pad_id] = {
            path: localPath,
            lastSyncedHash: newHash,
          };
          return "pushed";
        } catch (error) {
          if (error instanceof ApiError && error.status === 409) {
            // Server moved between manifest and push: same handling as
            // a both-changed conflict, local file stays untouched.
            return this.recordConflict(action, issues);
          }
          throw error;
        }
      }
      case "conflict":
        return this.recordConflict(action, issues);
      case "conflict-pending":
        return (
          `issue:${localPath} : conflit déjà signalé, copie serveur à côté. ` +
          `Fusionne dans le fichier local puis lance « Conflit résolu » ` +
          `avec ce fichier actif.`
        );
      case "untracked-collision":
        return (
          `issue:${localPath} : un fichier local non suivi occupe déjà ce ` +
          `chemin avec un autre contenu. Rien n'a été écrasé : renomme-le ` +
          `ou fusionne, puis relance la synchro.`
        );
      case "missing-local":
        return (
          `issue:${localPath} : fichier local supprimé. La suppression ne ` +
          `se propage pas : un Pull le recrée, ou restaure-le depuis la ` +
          `corbeille Obsidian.`
        );
      case "needs-pull":
        return `issue:${localPath} : modifié côté Alcove, lance un Pull/Sync.`;
      case "local-ahead":
        return `issue:${localPath} : modifié localement, lance un Push/Sync.`;
    }
  }

  private async recordConflict(
    action: PlannedAction,
    issues: string[],
  ): Promise<string> {
    const { entry, localPath } = action;
    const serverContent = await this.fetchPadContent(entry.pad_id);
    // The conflict copy is vault form (attachments extracted to
    // files, hash-named so they cannot collide with the local ones);
    // the tracked pending hash stays the canonical server hash.
    const vaultContent = await this.materialize(serverContent, localPath, issues);
    const copyPath = await this.writeConflictCopy(localPath, vaultContent);
    const previous = this.data.tracked[entry.pad_id];
    this.data.tracked[entry.pad_id] = {
      path: localPath,
      // Base stays where it was: neither side has won yet.
      lastSyncedHash: previous?.lastSyncedHash ?? entry.content_hash,
      pendingConflictServerHash: sha256Hex(serverContent),
    };
    return (
      `issue:${localPath} : conflit, version Alcove copiée dans ` +
      `« ${copyPath} », fichier local intact. Fusionne puis lance ` +
      `« Conflit résolu » avec le fichier actif.`
    );
  }

  /**
   * Explicit conflict resolution: the user merged by hand into the
   * active file and confirms pushing it on top of the current server
   * version (base_hash = current server hash, so a further server
   * move still 409s instead of being silently overwritten).
   */
  async resolveActiveFile(): Promise<void> {
    const active = this.app.workspace.getActiveFile();
    if (!active) {
      new Notice("Alcove : aucun fichier actif.");
      return;
    }
    const padId = Object.keys(this.data.tracked).find(
      (id) => normalizePath(this.data.tracked[id]!.path) === active.path,
    );
    if (!padId) {
      new Notice(
        "Alcove : ce fichier n'est pas suivi (aucun pad associé). " +
          "Lance d'abord une synchronisation.",
      );
      return;
    }
    const confirmed = await new ConfirmModal(
      this.app,
      "Pousser la version locale fusionnée ?",
      `« ${active.path} » remplacera le contenu du pad dans Alcove. ` +
        `Si le pad a encore changé côté serveur entre-temps, le push ` +
        `sera refusé (409) plutôt qu'écraser.`,
    ).openAndWait();
    if (!confirmed) return;
    try {
      const entries = await this.fetchManifest();
      const entry = entries.find((e) => e.pad_id === padId);
      if (!entry) {
        new Notice("Alcove : pad absent du manifest (corbeille serveur ?).");
        return;
      }
      const content = await this.app.vault.read(active);
      const canonical = await this.canonicalize(active.path, content);
      if (sha256Hex(canonical.content) === entry.content_hash) {
        this.data.tracked[padId] = {
          path: active.path,
          lastSyncedHash: entry.content_hash,
        };
        await this.savePluginData();
        new Notice("Alcove : déjà identique côté serveur, conflit clos.");
        return;
      }
      if (canonical.warnings.length > 0) {
        const serverContent = await this.fetchPadContent(padId);
        const blocking = blockingAttachmentWarnings(
          canonical.warnings,
          serverContent,
        );
        if (blocking.length > 0) {
          new Notice(
            "Alcove : push bloqué, pièce(s) jointe(s) non intégrable(s) : " +
              blocking.map((w) => w.message).join(" ; ") +
              ". Rien n'a été poussé.",
            10000,
          );
          return;
        }
      }
      const newHash = await this.pushPad(
        padId,
        canonical.content,
        entry.content_hash,
      );
      this.data.tracked[padId] = {
        path: active.path,
        lastSyncedHash: newHash,
      };
      await this.savePluginData();
      new Notice("Alcove : version fusionnée poussée, conflit résolu.");
    } catch (error) {
      new Notice(`Alcove : ${errorMessage(error)}`, 8000);
    }
  }

  /** Human-readable list of points needing attention, in the vault. */
  private async writeReport(mode: SyncMode, issues: string[]): Promise<void> {
    const prefix = this.data.settings.prefixFolder.trim();
    const path = normalizePath(
      prefix ? `${prefix}/Alcove sync - à voir.md` : "Alcove sync - à voir.md",
    );
    const lines = [
      "# Alcove Sync : points à voir",
      "",
      `Dernière synchro (${mode}) : ${new Date().toLocaleString()}.`,
      "Fichier généré par le plugin Alcove Sync, écrasé à chaque synchro",
      "qui signale quelque chose. Aucun contenu n'a été écrasé : les",
      "conflits sont dans des copies « (Alcove conflict <date>) ».",
      "",
      ...issues.map((issue) => `- ${issue}`),
      "",
    ];
    try {
      await this.writeVaultFile(path, lines.join("\n"));
    } catch {
      // The notice already carried the summary; a report failure must
      // not mask the sync result.
    }
  }
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401 || error.status === 403) {
      return (
        `${error.message} (vérifie le token et ses scopes ` +
        `pads:read + pads:write)`
      );
    }
    return error.message;
  }
  return error instanceof Error ? error.message : String(error);
}

class ConfirmModal extends Modal {
  private resolve: ((value: boolean) => void) | null = null;

  constructor(
    app: App,
    private title: string,
    private body: string,
  ) {
    super(app);
  }

  openAndWait(): Promise<boolean> {
    return new Promise((resolve) => {
      this.resolve = resolve;
      this.open();
    });
  }

  onOpen(): void {
    this.titleEl.setText(this.title);
    this.contentEl.createEl("p", { text: this.body });
    const buttons = this.contentEl.createDiv({
      cls: "alcove-sync-modal-buttons",
    });
    const cancel = buttons.createEl("button", { text: "Annuler" });
    cancel.addEventListener("click", () => this.finish(false));
    const confirm = buttons.createEl("button", {
      text: "Pousser",
      cls: "mod-cta",
    });
    confirm.addEventListener("click", () => this.finish(true));
  }

  onClose(): void {
    this.contentEl.empty();
    // Closing via Esc/backdrop counts as cancel.
    this.resolve?.(false);
    this.resolve = null;
  }

  private finish(value: boolean): void {
    const resolve = this.resolve;
    this.resolve = null;
    this.close();
    resolve?.(value);
  }
}

class AlcoveSettingTab extends PluginSettingTab {
  constructor(
    app: App,
    private plugin: AlcoveSyncPlugin,
  ) {
    super(app, plugin);
  }

  display(): void {
    const { containerEl } = this;
    containerEl.empty();
    containerEl.createEl("h2", {
      text: "Alcove Sync",
      cls: "alcove-sync-settings-title",
    });
    containerEl.createEl("p", {
      text:
        "Synchronise tes pads document Markdown d'Alcove avec ce vault. " +
        "Les conflits ne sont jamais écrasés : la version Alcove arrive " +
        "dans une copie « (Alcove conflict <date>) » à fusionner à la main.",
    });

    new Setting(containerEl)
      .setName("URL Alcove")
      .setDesc("Par exemple https://app-alcove.codicam.fr")
      .addText((text) =>
        text
          .setPlaceholder("https://app-alcove.codicam.fr")
          .setValue(this.plugin.data.settings.baseUrl)
          .onChange(async (value) => {
            this.plugin.data.settings.baseUrl = value.trim();
            await this.plugin.savePluginData();
          }),
      );

    new Setting(containerEl)
      .setName("Token API")
      .setDesc(
        "Token scopé pads:read + pads:write (Alcove → Settings → API " +
          "tokens). Stocké dans data.json du plugin, dans le vault : " +
          "ne partage pas ce fichier. Jamais journalisé.",
      )
      .addText((text) => {
        text.inputEl.type = "password";
        text
          .setPlaceholder("alcove_…")
          .setValue(this.plugin.data.settings.token)
          .onChange(async (value) => {
            this.plugin.data.settings.token = value.trim();
            await this.plugin.savePluginData();
          });
      });

    new Setting(containerEl)
      .setName("Dossier du vault")
      .setDesc(
        "Préfixe local des pads synchronisés (vide = racine du vault). " +
          "Ne déplace pas les fichiers déjà suivis.",
      )
      .addText((text) =>
        text
          .setPlaceholder("Alcove")
          .setValue(this.plugin.data.settings.prefixFolder)
          .onChange(async (value) => {
            this.plugin.data.settings.prefixFolder = value.trim();
            await this.plugin.savePluginData();
          }),
      );

    new Setting(containerEl)
      .setName("Dossier des pièces jointes")
      .setDesc(
        "Dossier, relatif à chaque note, où les pièces jointes " +
          "extraites d'Alcove sont écrites (vide = à côté de la note). " +
          "Les fichiers référencés par tes notes sont intégrés au push " +
          "dans la limite de 1,4 Mo par fichier ; au-delà, le push de " +
          "la note est bloqué et signalé, jamais tronqué.",
      )
      .addText((text) =>
        text
          .setPlaceholder("attachments")
          .setValue(this.plugin.data.settings.attachmentFolder)
          .onChange(async (value) => {
            this.plugin.data.settings.attachmentFolder = value.trim();
            await this.plugin.savePluginData();
          }),
      );

    new Setting(containerEl)
      .setName("Connexion")
      .setDesc("Vérifie l'URL et le token contre le manifest Alcove.")
      .addButton((button) =>
        button.setButtonText("Tester").onClick(() =>
          void this.plugin.testConnection(),
        ),
      );
  }
}
