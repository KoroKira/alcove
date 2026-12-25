import { api } from '@/api/client';

export interface PadStats { views: number; editors: number }

/** Statistiques d'un pad ; null si le serveur est injoignable. */
export async function fetchStats(padId: number): Promise<PadStats | null> {
  try {
    return await api.post<PadStats>('/stats', { padId });
  } catch {
    return null;
  }
}
