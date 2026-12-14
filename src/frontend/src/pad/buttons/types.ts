import type { ExcalidrawElement } from '@atyrode/excalidraw/element/types';
import type { ExcalidrawImperativeAPI } from '@atyrode/excalidraw/types';

export type ActionType = 'embed' | 'open-tab' | 'magnet';
export type TargetType = 'terminal' | 'code';
export type CodeVariant = 'vscode' | 'cursor';

export interface ActionButtonProps {
  target: TargetType;
  label?: string;
  allowedActions?: ActionType[];
  initialAction?: ActionType;
  initialCodeVariant?: CodeVariant;
  pathAnnotation?: string;
  initialShowOptions?: boolean;
  onSettingsToggle?: (isOpen: boolean) => void;
  element?: ExcalidrawElement | undefined;
  excalidrawAPI?: ExcalidrawImperativeAPI | undefined;
  settingsEnabled?: boolean; // Whether settings can be toggled
  backgroundColor?: string; // Custom background color for the button
}
