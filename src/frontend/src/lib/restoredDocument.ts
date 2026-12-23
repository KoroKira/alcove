import { apiFetch } from '../api/client';
import i18n from '../i18n';
export interface RestoredDocument {
  content: string;
  updatedAt: string;
}

/** Read both content and the new concurrency baseline before replacing a local draft. */
export async function reloadRestoredDocument(padId: string): Promise<RestoredDocument> {
  const response = await apiFetch(`/api/pad/${padId}`);
  if (!response.ok) throw new Error(i18n.t('errors.restoreReload', { status: response.status }));
  const data = await response.json();
  if (typeof data.content !== 'string' || typeof data.updated_at !== 'string' || !data.updated_at) {
    throw new Error(i18n.t('errors.restoreIncomplete'));
  }
  return { content: data.content, updatedAt: data.updated_at };
}
