import { useQuery } from '@tanstack/react-query';
import { api } from '../api/client';

export interface AppConfig {
  coderUrl: string;
  /** True only when the optional Coder workspace integration is fully configured server-side. */
  coderEnabled?: boolean;
  ttydUrl: string;
  posthogKey: string;
  posthogHost: string;
  devMode: boolean;
  demoMode?: boolean;
  /** False when the server has no Ollama by design (public demo): the
   * frontend must not poll /api/ai/ollama/api/tags, it can only 503. */
  ollamaEnabled?: boolean;
  registrationContactEmail: string;
}

const fetchAppConfig = ({ signal }: { signal: AbortSignal }): Promise<AppConfig> =>
  api.get('/api/app/config', { signal });

export const useAppConfig = (enabled = true) => {
  const { data, isLoading, error, isError } = useQuery<AppConfig, Error>({
    queryKey: ['appConfig'],
    queryFn: fetchAppConfig,
    enabled,
    staleTime: Infinity, // Config is not expected to change during a session
    gcTime: Infinity, // Renamed from cacheTime in v5
  });

  return {
    config: data,
    isLoadingConfig: isLoading,
    configError: error,
    isConfigError: isError,
  };
};
