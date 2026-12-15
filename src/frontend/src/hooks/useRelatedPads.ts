import { useQuery } from '@tanstack/react-query';
import { api } from '../api/client';

export interface RelatedPad {
  pad_id: string;
  pad_name: string;
  score: number;
  /** Provenance of the neighbour (youtube/audio/pdf/…), when known. */
  source_type?: string | null;
  source_author?: string | null;
}

interface RelatedPadsResponse {
  related?: RelatedPad[];
  reason?: string;
}

// "Smart Connections" — fetches the pads semantically closest to the current
// one. Reuses the same embeddings the RAG already computes; requires the pad
// to have been indexed at least once.
//
// Returns `null` while loading, `[]` when there are no matches (or the pad
// isn't indexed yet), otherwise the top-K matches sorted by score desc.
export function useRelatedPads(padId: string | undefined, topK = 5): {
  related: RelatedPad[] | null;
  notIndexed: boolean;
} {
  const { data, isPending } = useQuery({
    queryKey: ['relatedPads', padId, topK],
    queryFn: ({ signal }) => api.post<RelatedPadsResponse>('/api/ai/related-pads', {
      body: { pad_id: padId, top_k: topK },
      signal,
    }).catch(() => ({ related: [] } as RelatedPadsResponse)),
    enabled: Boolean(padId),
    staleTime: 60 * 1000,
    retry: false,
  });

  if (!padId || isPending) return { related: null, notIndexed: false };
  return {
    related: data?.related ?? [],
    notIndexed: data?.reason === 'not-indexed',
  };
}
