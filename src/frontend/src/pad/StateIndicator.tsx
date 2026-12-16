import React from 'react';
import { useTranslation } from 'react-i18next';
import './StateIndicator.scss';
import { useWorkspace, WorkspaceIntegrationDisabledError } from '../hooks/useWorkspace';

export const StateIndicator: React.FC = () => {
  const { t } = useTranslation();
  const { workspaceState, isLoadingState, stateError } = useWorkspace();

  // Coder is an optional integration: when it is not configured (503 +
  // stable code workspace_integration_disabled, see useWorkspace) there is
  // nothing to indicate. Render nothing instead of a permanent
  // "workspace disabled" banner in every pad that embeds this widget.
  if (stateError instanceof WorkspaceIntegrationDisabledError) {
    return null;
  }

  const getState = () => {
    if (isLoadingState) {
      return { modifier: 'starting', text: t('common.loading') }; // Orange
    }
    if (stateError) {
      return { modifier: 'error', text: t('workspace.loadError') }; // Light gray
    }
    if (!workspaceState) {
      return { modifier: 'unknown', text: t('workspace.unknown') }; // Dark gray
    }

    switch (workspaceState.state) {
      case 'pending':
        return { modifier: 'starting', text: t('workspace.pending') }; // Orange
      case 'starting':
        return { modifier: 'starting', text: t('workspace.starting') }; // Orange
      case 'running':
        return { modifier: 'running', text: t('workspace.running') }; // Green
      case 'stopping':
        return { modifier: 'stopping', text: t('workspace.stopping') }; // Orange
      case 'stopped':
        return { modifier: 'stopped', text: t('workspace.stopped') }; // Red
      case 'failed':
        return { modifier: 'error', text: t('workspace.failed') }; // Light gray
      case 'canceling':
        return { modifier: 'stopping', text: t('workspace.canceling') }; // Orange
      case 'canceled':
        return { modifier: 'stopped', text: t('workspace.canceled') }; // Red
      case 'deleting':
        return { modifier: 'stopping', text: t('workspace.deleting') }; // Orange
      case 'deleted':
        return { modifier: 'stopped', text: t('workspace.deleted') }; // Red
      default:
        return { modifier: 'unknown', text: t('workspace.unknownState', { state: workspaceState.state }) }; // Dark gray
    }
  };

  const { modifier, text } = getState();

  return (
    <div className={`state-indicator state-indicator--${modifier}`}>
      <div className="state-indicator__text">{text}</div>
    </div>
  );
};

export default StateIndicator;
