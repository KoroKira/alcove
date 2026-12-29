import { apiFetch } from '../api/client';
import i18n from '../i18n';
import { aiProvenanceMarkdown, filterThinkBlocks, type Message } from './chatTypes';
import { createManualSnapshot } from './manualSnapshot';

export async function saveChatPad(question: string, msg: Message): Promise<string> {
  const title = question.trim().slice(0, 60);
  const filters = Object.entries(msg.provenance?.filters ?? {})
    .map(([key, value]) => `${i18n.t('chatFilters.' + key)} — ${key === 'kind' ? i18n.t('chatFilters.' + value) : value}`);
  const parts = [
    `# ${title}`, '> ' + question.replace(/\n/g, '\n> '), filterThinkBlocks(msg.content),
    `## ${i18n.t('ai.notebookSources')}`,
  ];
  for (const [i, source] of (msg.sources ?? []).entries()) {
    const link = '/pad/' + encodeURIComponent(source.pad_id)
      + (source.timestamp_seconds != null ? '?t=' + source.timestamp_seconds : '');
    const name = source.pad_name.replace(/[\\[\]]/g, '\\$&');
    parts.push(`${source.n ?? i + 1}. [${name}](${link})`);
    if (source.chunk_text) parts.push('> ' + source.chunk_text.replace(/\n/g, '\n> '));
  }
  parts.push(aiProvenanceMarkdown(msg), filters.join(' · ') || i18n.t('chatFilters.all'));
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
