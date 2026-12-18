/**
 * Traceable human review of assistant answers (#255): ask the server to
 * stamp who/when on the persisted conversation message. The client only
 * identifies the answer (generation id, else index) and the intent;
 * the reviewer identity always comes from the server session.
 */
import { apiFetch } from '../api/client';
import type { AiProvenance, Message } from './chatTypes';

export async function markMessageReviewed(
  conversationId: string,
  msg: Message,
  messageIndex: number,
  reviewed: boolean,
): Promise<AiProvenance | undefined> {
  const r = await apiFetch(
    `/api/ai/conversations/${conversationId}/messages/review-mark`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ...(msg.provenance?.generationId
          ? { generation_id: msg.provenance.generationId }
          : { message_index: messageIndex }),
        reviewed,
      }),
    },
  );
  if (!r.ok) throw new Error(`review-mark failed (${r.status})`);
  const d = await r.json();
  return (d.provenance ?? undefined) as AiProvenance | undefined;
}
