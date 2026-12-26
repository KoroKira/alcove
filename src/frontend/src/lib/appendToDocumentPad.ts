import { apiFetch } from '../api/client';
import i18n from '../i18n';

const MAX_ATTEMPTS = 3;

export async function appendToDocumentPad(padId: string, content: string, request = apiFetch) {
  const path = `/api/pad/${padId}`;
  for (let attempt = 1; attempt <= MAX_ATTEMPTS; attempt++) {
    const read = await request(path);
    if (!read.ok) throw new Error(i18n.t('addFromLink.errorStatus', { status: read.status }));

    const pad = await read.json();
    const previous = pad?.content ?? pad?.data?.content;
    if (typeof previous !== 'string') throw new Error(i18n.t('addFromLink.existingPadUnreadable'));

    const updatedAt = pad.updated_at ?? pad.data?.updated_at;
    const write = await request(`${path}/doc`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        content: previous ? `${previous}\n\n${content}` : content,
        format: 'markdown',
        expected_updated_at: typeof updatedAt === 'string' && updatedAt.trim() ? updatedAt : undefined,
      }),
    });
    if (write.ok) return;
    if (write.status === 409 && attempt < MAX_ATTEMPTS) continue;
    throw new Error(i18n.t('addFromLink.errorStatus', { status: write.status }));
  }
}
