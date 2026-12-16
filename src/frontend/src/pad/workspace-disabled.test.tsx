import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

const { startWorkspace, stopWorkspace, WorkspaceIntegrationDisabledError } = vi.hoisted(() => {
  class WorkspaceIntegrationDisabledError extends Error {
    constructor() {
      super('Workspace management is not configured on this Alcove instance.');
      this.name = 'WorkspaceIntegrationDisabledError';
    }
  }
  return { startWorkspace: vi.fn(), stopWorkspace: vi.fn(), WorkspaceIntegrationDisabledError };
});

vi.mock('../hooks/useWorkspace', () => ({
  WorkspaceIntegrationDisabledError,
  useWorkspace: () => ({
    workspaceState: undefined,
    isLoadingState: false,
    stateError: new WorkspaceIntegrationDisabledError(),
    startWorkspace,
    isStarting: false,
    stopWorkspace,
    isStopping: false,
  }),
}));

import { StateIndicator } from './StateIndicator';
import { ControlButton } from './buttons/ControlButton';

describe('workspace UI when the integration is disabled', () => {
  beforeEach(() => {
    startWorkspace.mockClear();
    stopWorkspace.mockClear();
  });

  it('renders no status indicator when Coder is not configured', () => {
    const { container } = render(<StateIndicator />);

    expect(container.firstChild).toBeNull();
    expect(screen.queryByText('workspace.disabled')).toBeNull();
  });

  it('renders no start/stop control when Coder is not configured', () => {
    const { container } = render(<ControlButton />);

    expect(container.firstChild).toBeNull();
    expect(screen.queryByRole('button')).toBeNull();
    expect(startWorkspace).not.toHaveBeenCalled();
    expect(stopWorkspace).not.toHaveBeenCalled();
  });
});
