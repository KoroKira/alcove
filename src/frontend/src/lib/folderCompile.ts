/**
 * Folder compiler (#500): client for the deterministic, extractive
 * compiler at `/api/folder-compile` (see `services/folder_compile.py`
 * / `application/folder_compile.py`). There is no client-side model
 * call here at all -- unlike the cited summary (#489), composition is
 * entirely server-side and reuses the same lexical building blocks as
 * the Cmd+K sourced answer (#467): no Ollama, no network dependency
 * beyond this one API call.
 *
 * The plan itself (section titles) is proposed and edited entirely
 * client-side (`DEFAULT_PLAN`, from i18n so it is never hardcoded in
 * one language): the backend only ever sees the user-validated list
 * the "Compile" button sends.
 */
import i18n from '../i18n';
import { apiFetch } from '../api/client';

export const MAX_SECTIONS = 12;
export const MAX_SECTION_TITLE_CHARS = 120;

export interface CompileCitation {
  pad_id: string;
  pad_title: string;
  quote: string;
  prefix: string;
  suffix: string;
  start: number;
  end: number;
}

export interface CompileBullet {
  citation: CompileCitation;
}

export interface CompileSection {
  title: string;
  status: 'ok' | 'hole';
  bullets: CompileBullet[];
}

export interface CompileContradiction {
  section: string;
  citations: CompileCitation[];
}

export interface CompilationVersion {
  version: number;
  folder: string;
  owner_id: string;
  pads_considered: number;
  pads_truncated: boolean;
  sections_truncated: boolean;
  holes: string[];
  created_at: string | null;
  plan?: string[];
  sections?: CompileSection[];
  contradictions?: CompileContradiction[];
}

const DEFAULT_PLAN_SIZE = 8;

/** The default plan this session's UI language proposes; the user is
 * free to rename, add or remove sections before compiling. Stored as
 * numbered keys (not a JSON array) so it stays a plain string leaf
 * for the locale-quality tooling, like every other translated string. */
export function defaultPlan(): string[] {
  const plan: string[] = [];
  for (let i = 0; i < DEFAULT_PLAN_SIZE; i += 1) {
    const key = `folderCompile.defaultPlan${i}`;
    const value = i18n.t(key);
    if (value && value !== key) plan.push(value);
  }
  return plan;
}

async function parseError(resp: Response): Promise<string> {
  const detail = await resp.json().catch(() => ({}));
  return typeof detail.detail === 'string' ? detail.detail : `${resp.status}`;
}

export async function compileFolder(
  folder: string, plan: string[], options: { ownerId?: string; workspaceId?: string } = {},
): Promise<CompilationVersion> {
  const params = new URLSearchParams({ folder });
  const resp = await apiFetch(`/api/folder-compile?${params}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify({
      plan,
      ...(options.ownerId ? { owner_id: options.ownerId } : {}),
      ...(options.workspaceId ? { workspace_id: options.workspaceId } : {}),
    }),
  });
  if (!resp.ok) throw new Error(await parseError(resp));
  return resp.json();
}

export async function getFolderCompilation(
  folder: string, options: { ownerId?: string; workspaceId?: string } = {},
): Promise<{ latest: CompilationVersion | null; history: CompilationVersion[] }> {
  const params = new URLSearchParams({ folder });
  if (options.ownerId) params.set('owner_id', options.ownerId);
  if (options.workspaceId) params.set('workspace_id', options.workspaceId);
  const resp = await apiFetch(`/api/folder-compile?${params}`, { credentials: 'include' });
  if (!resp.ok) throw new Error(await parseError(resp));
  return resp.json();
}

export async function getFolderCompilationVersion(
  folder: string, version: number, options: { ownerId?: string; workspaceId?: string } = {},
): Promise<CompilationVersion> {
  const params = new URLSearchParams({ folder });
  if (options.ownerId) params.set('owner_id', options.ownerId);
  if (options.workspaceId) params.set('workspace_id', options.workspaceId);
  const resp = await apiFetch(`/api/folder-compile/versions/${version}?${params}`, { credentials: 'include' });
  if (!resp.ok) throw new Error(await parseError(resp));
  return resp.json();
}

/** Markdown export (#500): built client-side from an already-fetched
 * compilation -- citations are preserved as a pad link plus the exact
 * quoted passage, never dropped or paraphrased. */
export function compilationToMarkdown(compilation: CompilationVersion, folder: string): string {
  const lines: string[] = [`# ${folder}`, ''];
  for (const section of compilation.sections ?? []) {
    lines.push(`## ${section.title}`, '');
    if (section.status === 'hole' || section.bullets.length === 0) {
      lines.push(i18n.t('folderCompile.holeItem', { title: section.title }), '');
      continue;
    }
    for (const bullet of section.bullets) {
      const c = bullet.citation;
      lines.push(`> ${c.quote}`);
      lines.push(`— [${c.pad_title}](/pad/${c.pad_id})`, '');
    }
  }
  const contradictions = compilation.contradictions ?? [];
  if (contradictions.length > 0) {
    lines.push(`## ${i18n.t('folderCompile.contradictionsLabel')}`, '');
    for (const entry of contradictions) {
      lines.push(i18n.t('folderCompile.contradictionNote', { title: entry.section }));
      for (const c of entry.citations) {
        lines.push(`> ${c.quote}`);
        lines.push(`— [${c.pad_title}](/pad/${c.pad_id})`, '');
      }
    }
  }
  return lines.join('\n').trim() + '\n';
}
