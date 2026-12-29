import { apiFetch } from '../api/client';
import i18n from '../i18n';
import { aiProvenanceMarkdown, filterThinkBlocks, type Message } from './chatTypes';
import { createManualSnapshot } from './manualSnapshot';

export async function saveChatPad(question: string, msg: Message): Promise<string> {
  const title = question.trim().slice(0, 60);
  const scope = msg.provenance?.answerScope ?? 'base';
  const filters = Object.entries(msg.provenance?.filters ?? {})
    .map(([key, value]) => `${i18n.t('chatFilters.' + key)} — ${key === 'kind' ? i18n.t('chatFilters.' + value) : value}`);
  const parts = [
    `# ${title}`, '> ' + question.replace(/\n/g, '\n> '), filterThinkBlocks(msg.content),
  ];
  // Two separate, labelled sections (#508) — the library's cited pads and
  // the web's explicit sources are never merged into one list, even when
  // the periphery was "both".
  if (scope !== 'web' && (msg.sources ?? []).length > 0) {
    parts.push(`## ${i18n.t('ai.notebookSources')}`);
    for (const [i, source] of (msg.sources ?? []).entries()) {
      const link = '/pad/' + encodeURIComponent(source.pad_id)
        + (source.timestamp_seconds != null ? '?t=' + source.timestamp_seconds : '');
      const name = source.pad_name.replace(/[\\[\]]/g, '\\$&');
      parts.push(`${source.n ?? i + 1}. [${name}](${link})`);
      if (source.chunk_text) parts.push('> ' + source.chunk_text.replace(/\n/g, '\n> '));
    }
  }
  if (scope !== 'base' && (msg.provenance?.webSources ?? []).length > 0) {
    parts.push(`## ${i18n.t('webSources.heading')}`);
    for (const ws of msg.provenance?.webSources ?? []) {
      const name = (ws.title || ws.url).replace(/[\\[\]]/g, '\\$&');
      const when = ws.accessedAt ? ` — ${i18n.t('webSources.accessedOn', { date: ws.accessedAt })}` : '';
      parts.push(`- [${name}](${ws.url})${when}`);
    }
  }
  parts.push(
    aiProvenanceMarkdown(msg),
    `${i18n.t('answerScope.legend')} : ${i18n.t('answerScope.' + scope)}`,
    filters.join(' · ') || i18n.t('chatFilters.all'),
  );
  const response = await apiFetch('/api/pad/new', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(msg.provenance?.generationId ? { 'Idempotency-Key': 'chat-' + msg.provenance.generationId } : {}),
    },
    body: JSON.stringify({ pad_type: 'document', display_name: title, content: parts.join('\n\n') }),
  });
  if (!response.ok) throw new Error('Pad creation failed');
  const { id } = await response.json();
  if (!id) throw new Error('Missing pad id');
  await createManualSnapshot(id);
  return id;
}
