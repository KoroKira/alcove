import React, { useState, useRef, useEffect } from 'react';
import type { NonDeleted, ExcalidrawEmbeddableElement } from '@atyrode/excalidraw/element/types';
import type { AppState, ExcalidrawImperativeAPI } from '@atyrode/excalidraw/types';
import StateIndicator from './StateIndicator';
import ControlButton from './buttons/ControlButton';
import { ActionButtonGrid } from './buttons';
import { useWorkspace, WorkspaceIntegrationDisabledError } from '../hooks/useWorkspace';
import { useTranslation } from 'react-i18next';
import './Dashboard.scss';

// Direct import from types
type TargetType = 'terminal' | 'code';
type CodeVariant = 'vscode' | 'cursor';
type ActionType = 'embed' | 'open-tab' | 'magnet';

// Define ActionButtonConfig interface locally
interface ActionButtonConfig {
  target: TargetType;
  initialCodeVariant?: CodeVariant;
  initialAction: ActionType;
  allowedActions: ActionType[];
  initialShowOptions?: boolean;
}

interface DashboardProps {
  element: NonDeleted<ExcalidrawEmbeddableElement>;
  appState: AppState;
  excalidrawAPI?: ExcalidrawImperativeAPI | undefined;
}

export const Dashboard: React.FC<DashboardProps> = ({
  element,
  appState,
  excalidrawAPI
}) => {

  const { t } = useTranslation();
  const { workspaceState, isLoadingState, stateError } = useWorkspace();

  const getWelcomeMessage = () => {
    if (isLoadingState) {
      return t('workspace.msgLoading');
    }
    if (stateError) {
      if (stateError instanceof WorkspaceIntegrationDisabledError) {
        return t('workspace.notConfiguredHint');
      }
      return t('workspace.msgLoadError');
    }
    if (!workspaceState) {
      return t('workspace.msgLoading');
    }

    switch (workspaceState.state) {
      case 'pending':
        return t('workspace.msgPending');
      case 'starting':
        return t('workspace.msgStarting');
      case 'stopping':
        return t('workspace.msgStopping');
      case 'stopped':
        return t('workspace.msgStopped');
      case 'failed':
        return t('workspace.msgFailed');
      case 'canceling':
        return t('workspace.msgCanceling');
      case 'canceled':
        return t('workspace.msgCanceled');
      case 'deleting':
        return t('workspace.msgDeleting');
      case 'deleted':
        return t('workspace.msgDeleted');
      default:
        return t('workspace.msgStatus', { state: workspaceState.state });
    }
  };

  const buttonConfigs: ActionButtonConfig[] = [
    // First row: Terminal buttons
    {
      target: 'terminal' as TargetType,
      initialAction: 'embed' as ActionType,
      allowedActions: ['embed', 'open-tab'] as ActionType[],
      initialShowOptions: false
    },

    {
      target: 'terminal' as TargetType,
      initialAction: 'open-tab' as ActionType,
      allowedActions: ['embed', 'open-tab'] as ActionType[],
      initialShowOptions: false
    },

    // Second row: VSCode buttons
    {
      target: 'code' as TargetType,
      initialCodeVariant: 'vscode' as CodeVariant,
      initialAction: 'embed' as ActionType,
      allowedActions: ['embed', 'open-tab', 'magnet'] as ActionType[],
      initialShowOptions: false
    },

    {
      target: 'code' as TargetType,
      initialCodeVariant: 'vscode' as CodeVariant,
      initialAction: 'open-tab' as ActionType,
      allowedActions: ['embed', 'open-tab', 'magnet'] as ActionType[],
      initialShowOptions: false
    },

    // Third row: Desktop buttons
    {
      target: 'code' as TargetType,
      initialCodeVariant: 'vscode' as CodeVariant,
      initialAction: 'magnet' as ActionType,
      allowedActions: ['embed', 'open-tab', 'magnet'] as ActionType[],
      initialShowOptions: false
    },

    {
      target: 'code' as TargetType,
      initialCodeVariant: 'cursor' as CodeVariant,
      initialAction: 'magnet' as ActionType,
      allowedActions: ['magnet'] as ActionType[],
      initialShowOptions: false
    },
  ];

  // State to track if there's enough space for the bottom section
  const [showBottomSection, setShowBottomSection] = useState(true);
  // Reference to the dashboard container
  const dashboardRef = useRef<HTMLDivElement>(null);

  // Set up resize observer to check if there's enough space
  useEffect(() => {
    // Minimum height required for the ActionButtonGrid to render properly
    const MIN_REQUIRED_HEIGHT = 200; // Adjust this value based on your design

    const checkSize = () => {
      if (dashboardRef.current) {
        const dashboardHeight = dashboardRef.current.clientHeight;
        // Determine if there's enough space for the bottom section
        setShowBottomSection(dashboardHeight >= MIN_REQUIRED_HEIGHT);
      }
    };

    // Create a ResizeObserver to monitor size changes
    const resizeObserver = new ResizeObserver(checkSize);

    // Start observing the dashboard element
    if (dashboardRef.current) {
      resizeObserver.observe(dashboardRef.current);
    }

    // Initial size check
    checkSize();

    // Clean up the observer when component unmounts
    return () => {
      if (dashboardRef.current) {
        resizeObserver.unobserve(dashboardRef.current);
      }
      resizeObserver.disconnect();
    };
  }, []);

  const coderDisabled = stateError instanceof WorkspaceIntegrationDisabledError;

  return (
    <div className="dashboard" ref={dashboardRef}>
      {!coderDisabled && (
        <div className={`dashboard__top-section ${!showBottomSection ? 'dashboard__top-section--full-height' : ''}`}>
          <StateIndicator />
          <ControlButton />
        </div>
      )}
      {showBottomSection && (
        <div className="dashboard__bottom-section">
          {workspaceState?.state === 'running' ? (
            <ActionButtonGrid
              buttonConfigs={buttonConfigs}
              element={element}
              excalidrawAPI={excalidrawAPI}
            />
          ) : coderDisabled ? null : (
            <div className="dashboard__welcome-message">
              <h1 className="dashboard__welcome-message__title">
                {getWelcomeMessage()}
              </h1>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default Dashboard;
