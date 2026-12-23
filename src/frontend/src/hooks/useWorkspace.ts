import { useMemo } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from '../api/client';
import i18n from '../i18n';
import { useAppConfig } from './useAppConfig';

// Matches the Pydantic model in workspace_router.py
export interface WorkspaceState {
  id: string;
  state: string; // e.g., "pending", "starting", "running", "stopping", "stopped", "failed", "canceling", "canceled", "deleting", "deleted"
  name: string;
  username: string;
  base_url: string;
  agent: string;
}

export class WorkspaceIntegrationDisabledError extends Error {
  constructor() {
    super(i18n.t('workspace.notConfiguredHint'));
    this.name = 'WorkspaceIntegrationDisabledError';
  }
}

const isWorkspaceIntegrationDisabled = (error: unknown): error is WorkspaceIntegrationDisabledError =>
  error instanceof WorkspaceIntegrationDisabledError;

const detailMessage = (detail: unknown): string | undefined => {
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object' && 'message' in detail && typeof detail.message === 'string') {
    return detail.message;
  }
  return undefined;
};

const detailCode = (detail: unknown): string | undefined => {
  if (detail && typeof detail === 'object' && 'code' in detail && typeof detail.code === 'string') {
    return detail.code;
  }
  return undefined;
};

// The backend contract is the stable detail.code; the message substring is
// only a fallback for string details from older deployments. Keying on the
// English message alone would silently re-enable retries and 5 s polling
// forever if the wording ever changed.
const isDisabledDetail = (status: number, detail: unknown): boolean =>
  status === 503 &&
  (detailCode(detail) === 'workspace_integration_disabled' ||
    (detailMessage(detail)?.includes('not configured') ?? false));

const WORKSPACE_QUERY_KEY = ['workspaceState'];

// API function to fetch workspace state (https://pkg.go.dev/github.com/coder/coder/codersdk#WorkspaceStatus)
const fetchWorkspaceState = async (): Promise<WorkspaceState> => {
  try {
    const response = await apiFetch('/api/workspace/state');

    if (!response.ok) {
      let errorMessage = `Failed to fetch workspace state. Status: ${response.status}`;
      let detail: unknown;
      try {
        const errorData = await response.json();
        detail = errorData?.detail;
        errorMessage = detailMessage(detail) ?? errorMessage;
      } catch (e) {
        // Ignore if error response cannot be parsed
      }
      if (isDisabledDetail(response.status, detail)) {
        throw new WorkspaceIntegrationDisabledError();
      }
      throw new Error(errorMessage);
    }

    const jsonData = await response.json();
    
    if (!jsonData || typeof jsonData.state !== 'string') {
        throw new Error('Invalid data structure received for workspace state.');
    }

    return jsonData as WorkspaceState;

  } catch (error) {
    throw error;
  }
};

const callWorkspaceAction = async (path: string, fallback: string): Promise<unknown> => {
  const response = await apiFetch(path, { method: 'POST' });
  if (!response.ok) {
    let detail: unknown;
    try {
      const errorData = await response.json();
      detail = errorData?.detail;
    } catch (e) {
      // Error response parsing failed
    }
    if (isDisabledDetail(response.status, detail)) {
      throw new WorkspaceIntegrationDisabledError();
    }
    // detail can be an object ({code, message}); never surface it raw or
    // the UI shows "[object Object]".
    throw new Error(detailMessage(detail) ?? fallback);
  }
  return response.json();
};

// API function to start the workspace
const callStartWorkspace = (): Promise<unknown> =>
  callWorkspaceAction('/api/workspace/start', i18n.t('workspace.startError'));

// API function to stop the workspace
const callStopWorkspace = (): Promise<unknown> =>
  callWorkspaceAction('/api/workspace/stop', i18n.t('workspace.stopError'));

export const useWorkspace = () => {
  const queryClient = useQueryClient();
  const { config, isLoadingConfig, isConfigError } = useAppConfig();

  // The app config (already fetched for every session) says whether the
  // optional Coder integration exists on this instance. When it does not,
  // /api/workspace/state can only answer 503 workspace_integration_disabled,
  // so do not fire it at all: synthesize the same disabled error locally and
  // the UI renders exactly as before, minus a broken-looking request (and
  // its console error) on every canvas/dashboard pad. Older backends without
  // coderEnabled fall back to coderUrl; a failed config fetch falls back to
  // probing the endpoint, as before.
  const integrationDisabled =
    !!config && !(config.coderEnabled ?? Boolean(config.coderUrl));
  const disabledError = useMemo(
    () => (integrationDisabled ? new WorkspaceIntegrationDisabledError() : null),
    [integrationDisabled],
  );

  const {
    data: workspaceState,
    isLoading: isQueryLoading,
    error: queryError,
    isError: isQueryError,
    refetch: refetchWorkspaceState,
  } = useQuery<WorkspaceState, Error>({
    queryKey: WORKSPACE_QUERY_KEY,
    queryFn: fetchWorkspaceState,
    enabled: !integrationDisabled && (!!config || isConfigError),
    // A missing optional integration is a permanent configuration state for
    // this deployment. Retrying its 503 only delays the disabled UI and adds
    // three avoidable requests on every page load.
    retry: (failureCount, error) =>
      !isWorkspaceIntegrationDisabled(error) && failureCount < 3,
    // Do not repeatedly hit the API when this optional integration is not set
    // up. Other workspace errors can recover, so keep polling those.
    refetchInterval: (query) =>
      isWorkspaceIntegrationDisabled(query.state.error) ? false : 5000,
  });

  const guardDisabled = async (action: () => Promise<unknown>): Promise<unknown> => {
    if (integrationDisabled) throw new WorkspaceIntegrationDisabledError();
    return action();
  };

  const startMutation = useMutation<unknown, Error, void>({
    mutationFn: () => guardDisabled(callStartWorkspace),
    onSuccess: () => {
      // Invalidate and refetch workspace state after starting
      queryClient.invalidateQueries({ queryKey: WORKSPACE_QUERY_KEY });
    },
  });

  const stopMutation = useMutation<unknown, Error, void>({
    mutationFn: () => guardDisabled(callStopWorkspace),
    onSuccess: () => {
      // Invalidate and refetch workspace state after stopping
      queryClient.invalidateQueries({ queryKey: WORKSPACE_QUERY_KEY });
    },
  });

  return {
    workspaceState,
    // While the config is still loading the query is parked; report loading
    // so widgets do not flash an "unknown/error" state before we know
    // whether the integration exists.
    isLoadingState: isLoadingConfig || isQueryLoading,
    stateError: disabledError ?? queryError,
    isStateError: !!disabledError || isQueryError,
    refetchWorkspaceState,

    startWorkspace: startMutation.mutate,
    isStarting: startMutation.isPending,
    startError: startMutation.error,
    isStartError: startMutation.isError,

    stopWorkspace: stopMutation.mutate,
    isStopping: stopMutation.isPending,
    stopError: stopMutation.error,
    isStopError: stopMutation.isError,
  };
};
