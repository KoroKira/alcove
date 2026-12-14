import { useCallback } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../api/client';

export interface MemorySlot {
  slug: string;
  display_name: string;
  content: string;
  pad_id: string | null;
  updated_at: string | null;
}

export interface MemoryProposal {
  target: string;
  section: string | null;
  content: string;
  reason: string | null;
}

export interface AgentMemory {
  slots: MemorySlot[];
  loading: boolean;
  refresh: () => Promise<void>;
  write: (
    slug: string,
    op: 'append' | 'replace_section' | 'replace',
    content: string,
    section?: string | null,
    reason?: string | null,
  ) => Promise<boolean>;
  extract: (
    messages: { role: string; content: string }[],
  ) => Promise<MemoryProposal | null>;
}

const MEMORY_KEY = ['agentMemory'] as const;

// Small hook backing the "Mémoire" pane and the after-turn "should I save this?"
// proposal. All operations are user-confirmed: extract only proposes; write only
// runs when the user hits Accept.
export function useAgentMemory(): AgentMemory {
  const queryClient = useQueryClient();
  const { data, isFetching, refetch } = useQuery({
    queryKey: MEMORY_KEY,
    queryFn: ({ signal }) =>
      api.get<{ slots?: MemorySlot[] }>('/api/ai/memory', { signal, retries: 0 }),
    retry: false,
  });

  const refresh = useCallback(async () => {
    await refetch().catch(() => undefined);
  }, [refetch]);

  const writeMutation = useMutation({
    mutationFn: (body: {
      slug: string;
      op: 'append' | 'replace_section' | 'replace';
      content: string;
      section: string | null;
      reason: string | null;
    }) => api.post('/api/ai/memory/write', { body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: MEMORY_KEY }),
  });

  const write = useCallback(async (
    slug: string,
    op: 'append' | 'replace_section' | 'replace',
    content: string,
    section?: string | null,
    reason?: string | null,
  ): Promise<boolean> => {
    try {
      await writeMutation.mutateAsync({
        slug, op, content, section: section ?? null, reason: reason ?? null,
      });
      return true;
    } catch {
      return false;
    }
  }, [writeMutation]);

  const extract = useCallback(async (
    messages: { role: string; content: string }[],
  ): Promise<MemoryProposal | null> => {
    try {
      const { memoryExtract } = await import('../lib/aiPrompts');
      const model = localStorage.getItem('pad-ws-ai-model') || 'llama3.2';
      const p = await memoryExtract(model, messages);
      if (!p) return null;
      return { target: p.target, section: p.section, content: p.content, reason: p.reason };
    } catch { return null; }
  }, []);

  return {
    slots: data?.slots ?? [],
    loading: isFetching,
    refresh,
    write,
    extract,
  };
}
