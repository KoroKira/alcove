import { api } from '@/api/client';

export interface PadSummary { id: number; title: string }

export async function listPads(): Promise<PadSummary[]> {
  const res = await api.get<{ items: PadSummary[] }>('/pads');
  return res.items;
}
