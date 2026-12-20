import { PureComponent } from 'react';
import type { ExcalidrawImperativeAPI, AppState, SocketId, Collaborator as ExcalidrawCollaboratorType } from '@atyrode/excalidraw/types';
import type { ExcalidrawElement as ExcalidrawElementType } from '@atyrode/excalidraw/element/types';
import {
  viewportCoordsToSceneCoords,
  getSceneVersion,
  reconcileElements,
  restoreElements
} from '@atyrode/excalidraw';
import throttle from 'lodash.throttle';
import isEqual from 'lodash.isequal';

import Portal from './Portal';
import { sceneBroadcastIntervalMs, TrailingThrottle } from './broadcastThrottle';
import { pointerClientCoords } from './pointerEvent';
import type { WebSocketMessage, ConnectionStatus } from './Portal';
import type { UserInfo } from '../../hooks/useAuthStatus';
import { debounce, type DebouncedFunction } from '../debounce';
import { POINTER_MOVE_THROTTLE_MS, ENABLE_PERIODIC_FULL_SYNC, PERIODIC_FULL_SYNC_INTERVAL_MS } from '../../constants';

interface PointerData {
  x: number;
  y: number;
  tool: 'laser' | 'pointer';
  button?: 'up' | 'down';
}

interface IncomingCollaborator {
  user_id?: string;
  username: string;
  pointer?: PointerData;
  button?: 'up' | 'down';
  selectedElementIds?: AppState['selectedElementIds'];
  userState?: Collaborator['userState'];
  color?: Collaborator['color'];
  avatarUrl?: string;
}

/** Shape of the `data` payload on incoming collab messages (wire format). */
interface CollabMessageData {
  username?: string;
  pointer?: PointerData;
  button?: 'up' | 'down';
  elements?: ExcalidrawElementType[];
  update_subtype?: string;
  collaboratorsList?: IncomingCollaborator[];
}

export interface Collaborator {
  id: SocketId;
  pointer?: PointerData;
  button?: 'up' | 'down' | undefined;
  selectedElementIds?: AppState['selectedElementIds'];
  username?: string;
  userState?: 'active' | 'away' | 'idle';
  color?: { background: string; stroke: string };
  avatarUrl?: string;
}

const getRandomCollaboratorColor = () => {
  const colors = [
    { background: "#5C2323", stroke: "#FF6B6B" }, { background: "#1E4620", stroke: "#6BCB77" },
    { background: "#1A3A5F", stroke: "#4F9CF9" }, { background: "#5F4D1C", stroke: "#FFC83D" },
    { background: "#3A1E5C", stroke: "#C56CF0" }, { background: "#5F3A1C", stroke: "#FF9F43" },
    { background: "#1E4647", stroke: "#5ECED4" }, { background: "#4E1A3A", stroke: "#F368BC" },
  ];
  return colors[Math.floor(Math.random() * colors.length)] ?? { background: "#5C2323", stroke: "#FF6B6B" };
};

interface CollabProps {
  excalidrawAPI: ExcalidrawImperativeAPI | null;
  user: UserInfo | null;
  isOnline: boolean;
  isLoadingAuth: boolean;
  padId: string | null;
}

interface CollabState {
  errorMessage: string | null;
  connectionStatus: ConnectionStatus;
  username: string;
  collaborators: Map<SocketId, Collaborator>;
  lastProcessedSceneVersion: number;
}


/**
 * restoreElements() normalizes wire elements (defaults, fractional index
 * migration) but also bumps `version` by 1 and assigns a fresh random
 * `versionNonce`. Left as-is, every remote element looks newer than the
 * sender's copy: simultaneous same-version edits swap instead of
 * converging, and a stale tie-loser overwrites newer local state.
 * Re-apply the wire version/nonce so reconciliation (and the backend
 * canvas worker, which uses the same rule) breaks ties deterministically:
 * higher version wins, lower versionNonce wins ties.
 */
const restoreRemoteElements = (remoteElements: ExcalidrawElementType[]): ExcalidrawElementType[] => {
  const wireById = new Map(remoteElements.map((element) => [element.id, element]));
  return restoreElements(remoteElements, null).map((restored) => {
    const wire = wireById.get(restored.id);
    return wire ? { ...restored, version: wire.version, versionNonce: wire.versionNonce } : restored;
  }) as ExcalidrawElementType[];
};

class Collab extends PureComponent<CollabProps, CollabState> {
  // `declare` tells TS the base class already owns these fields — we're only
  // narrowing types, not shadowing them. Without it TS 5+ errors out.
  declare readonly state: CollabState;
  declare props: CollabProps;
  private portal: Portal;
  private debouncedBroadcastAppState: DebouncedFunction<[AppState]>;
  private lastSentAppState: AppState | null = null;

  private throttledOnPointerMove: ReturnType<typeof throttle<(event: PointerEvent) => void>> | null = null;
  private unsubExcalidrawPointerDown: (() => void) | null = null;
  private unsubExcalidrawPointerUp: (() => void) | null = null;
  private unsubExcalidrawSceneChange: (() => void) | null = null;
  private lastBroadcastedSceneVersion: number = -1;
  // Issue #55: coalesce drag-frame broadcasts at a rate scaled to pad
  // size; the backend worker pays a full-pad JSON read/rewrite per
  // message, so pointer-rate broadcasts on a 5k+ pad outrun it.
  private sceneBroadcastThrottle = new TrailingThrottle();
  private isInitialLoad: boolean = true;
  // True once the server snapshot for the current pad has been applied.
  // Later SCENE_INITs are reconnect resyncs and must reconcile, not replace.
  private hasReceivedSceneInit: boolean = false;

  constructor(props: CollabProps) {
    super(props);
    this.state = {
      errorMessage: null,
      connectionStatus: 'Uninstantiated',
      username: props.user?.username || props.user?.id || '',
      collaborators: new Map(),
      lastProcessedSceneVersion: -1,
    };

    this.portal = new Portal(
      this,
      props.padId,
      props.user,
      props.isOnline, // Passing isOnline as isAuthenticated
      props.isLoadingAuth,
      this.handlePortalStatusChange,
      this.handlePortalMessage
    );

    this.throttledOnPointerMove = throttle((event: PointerEvent) => {
      this.handlePointerMove(event);
    }, POINTER_MOVE_THROTTLE_MS);

    this.debouncedBroadcastAppState = debounce((appState: AppState) => {
      if (this.portal.isOpen() && this.props.isOnline) {
        if (!this.lastSentAppState || !isEqual(this.lastSentAppState, appState)) {
          if (this.lastSentAppState) {
            const changes = this.detectAppStateChanges(this.lastSentAppState, appState);
            if (Object.keys(changes).length > 0) {
              console.debug('[alcove] AppState changes detected:', changes);
              this.portal.broadcastAppStateUpdate(appState);
              this.lastSentAppState = { ...appState };
            }
          } else {
            this.portal.broadcastAppStateUpdate(appState);
            this.lastSentAppState = { ...appState };
          }
        }
      }
    }, 500);
  }

  /* AppState Change Detection */

  private detectAppStateChanges = (oldState: AppState, newState: AppState): Record<string, { old: unknown, new: unknown }> => {
    const changes: Record<string, { old: unknown, new: unknown }> = {};

    // Get all unique keys from both old and new state
    const allKeys = new Set([
      ...Object.keys(oldState),
      ...Object.keys(newState)
    ]);

    // Compare each field dynamically, but exclude collaborators field
    allKeys.forEach(field => {
      if (field === 'collaborators') return;

      const oldValue = oldState[field as keyof AppState];
      const newValue = newState[field as keyof AppState];

      if (this.hasChanged(oldValue, newValue)) {
        changes[field] = {
          old: this.serializeValue(oldValue),
          new: this.serializeValue(newValue)
        };
      }
    });

    return changes;
  };

  private hasChanged = (oldValue: unknown, newValue: unknown): boolean => {
    // Handle Maps (like selectedElementIds)
    if (oldValue instanceof Map && newValue instanceof Map) {
      if (oldValue.size !== newValue.size) return true;
      const oldEntries = Array.from(oldValue.entries());
      for (const [key, value] of oldEntries) {
        if (!newValue.has(key) || newValue.get(key) !== value) return true;
      }
      return false;
    }

    // Handle objects with zoom value
    if (typeof oldValue === 'object' && typeof newValue === 'object' && oldValue !== null && newValue !== null) {
      // Special handling for zoom object
      if ('value' in oldValue && 'value' in newValue) {
        return (oldValue as {value: unknown}).value !== (newValue as {value: unknown}).value;
      }
      return JSON.stringify(oldValue) !== JSON.stringify(newValue);
    }

    // Handle primitives
    return oldValue !== newValue;
  };

  private serializeValue = (value: unknown): unknown => {
    if (value instanceof Map) {
      return Object.fromEntries(value);
    }
    if (typeof value === 'object' && value !== null) {
      return { ...value };
    }
    return value;
  };

  /* Component Lifecycle */

  componentDidMount() {
    if (this.portal) {
      this.portal.initiate();
    }

    if (this.props.user) {
      this.updateUsername(this.props.user);
    }
    this.updateExcalidrawCollaborators(); // Initial update for collaborators
    this.addPointerEventListeners();
    this.addSceneChangeListeners();

    // Initialize lastBroadcastedSceneVersion
    if (this.props.excalidrawAPI) {
      const initialElements = this.props.excalidrawAPI.getSceneElementsIncludingDeleted();
      // Set initial broadcast version.
      this.lastBroadcastedSceneVersion = getSceneVersion(initialElements);
      // Also set the initial processed version from local state
      this.setState({ lastProcessedSceneVersion: this.lastBroadcastedSceneVersion });
    }
    if (this.props.isOnline && this.props.padId) {
      // Potentially call a method to broadcast initial scene if this client is the first or needs to sync
      // this.broadcastFullSceneUpdate(true); // Example: true for SCENE_INIT
    }

    // Start periodic full sync if enabled
    if (ENABLE_PERIODIC_FULL_SYNC) {
      this.startPeriodicFullSync();
    }

    this.isInitialLoad = false;
  }

  componentDidUpdate(prevProps: CollabProps, prevState: CollabState) {
    if (
      this.props.user !== prevProps.user ||
      this.props.isOnline !== prevProps.isOnline ||
      this.props.isLoadingAuth !== prevProps.isLoadingAuth
    ) {
      this.updateUsername(this.props.user); // Update username if user object changed
      this.portal.updateAuthInfo(this.props.user, this.props.isOnline, this.props.isLoadingAuth);
    }

    if (this.props.padId !== prevProps.padId) {
      // Deliver the old pad's final drag state before switching away.
      this.sceneBroadcastThrottle.flush();
      this.debouncedBroadcastAppState.cancel();
      this.lastSentAppState = null;
      this.lastBroadcastedSceneVersion = -1;
      this.isInitialLoad = true;
      this.hasReceivedSceneInit = false;

      // Clear the canvas so the old pad's elements don't bleed into the new pad
      if (this.props.excalidrawAPI) {
        this.props.excalidrawAPI.updateScene({ elements: [], commitToHistory: false } as Parameters<typeof this.props.excalidrawAPI.updateScene>[0]);
      }

      this.portal.updatePadId(this.props.padId);
      this.setState({
        collaborators: new Map(),
        lastProcessedSceneVersion: -1,
        username: this.props.user?.username || this.props.user?.id || '',
      });
    }

    if (this.state.collaborators !== prevState.collaborators) {
      if (this.updateExcalidrawCollaborators) this.updateExcalidrawCollaborators();
    }
  }

  componentWillUnmount() {
    this.sceneBroadcastThrottle.flush();
    this.portal.closePortal(); // Changed from close()
    this.removePointerEventListeners();
    if (this.throttledOnPointerMove && typeof this.throttledOnPointerMove.cancel === 'function') {
      this.throttledOnPointerMove.cancel();
    }
    this.debouncedBroadcastAppState.cancel();
    this.removeSceneChangeListeners();
    this.stopPeriodicFullSync(); // Stop periodic sync on unmount
  }

  /* Periodic Full Sync */

  private periodicFullSyncIntervalId: ReturnType<typeof setInterval> | null = null;

  private startPeriodicFullSync = () => {
    if (this.periodicFullSyncIntervalId !== null) {
      // Already running
      return;
    }
    this.periodicFullSyncIntervalId = setInterval(() => {
      if (this.props.excalidrawAPI && this.portal.isOpen() && this.props.isOnline) {
        console.debug('[alcove] Performing periodic full scene sync.');
        const allCurrentElements = this.props.excalidrawAPI.getSceneElementsIncludingDeleted();
        this.portal.broadcastSceneUpdate('SCENE_UPDATE', allCurrentElements, true);
        this.lastBroadcastedSceneVersion = getSceneVersion(allCurrentElements);
      }
    }, PERIODIC_FULL_SYNC_INTERVAL_MS);
  };

  private stopPeriodicFullSync = () => {
    if (this.periodicFullSyncIntervalId !== null) {
      clearInterval(this.periodicFullSyncIntervalId);
      this.periodicFullSyncIntervalId = null;
      console.debug('[alcove] Stopped periodic full scene sync.');
    }
  };


  /* Pointer */

  private addPointerEventListeners = () => {
    if (!this.props.excalidrawAPI) return;
    if (this.throttledOnPointerMove) document.addEventListener('pointermove', this.throttledOnPointerMove);
    // The fork's two callbacks do NOT hand over the same event shape:
    // onPointerDown gets React's synthetic event, onPointerUp gets the
    // native PointerEvent (window listener). Reading `.nativeEvent` on
    // the latter threw on every pointer-up, before the fork finalised
    // the stroke, so touch drawing only worked every other gesture.
    // pointerClientCoords accepts both shapes and never throws.
    this.unsubExcalidrawPointerDown = this.props.excalidrawAPI.onPointerDown(
      (_activeTool, _pointerDownState, event) => this.handlePointerInteraction('down', event)
    );
    this.unsubExcalidrawPointerUp = this.props.excalidrawAPI.onPointerUp(
      (_activeTool, _pointerUpState, event) => this.handlePointerInteraction('up', event)
    );
  };

  private removePointerEventListeners = () => {
    if (this.throttledOnPointerMove) document.removeEventListener('pointermove', this.throttledOnPointerMove);
    if (this.unsubExcalidrawPointerDown) this.unsubExcalidrawPointerDown();
    if (this.unsubExcalidrawPointerUp) this.unsubExcalidrawPointerUp();
    this.unsubExcalidrawPointerDown = null;
    this.unsubExcalidrawPointerUp = null;
  };

  private handlePointerInteraction = (button: 'down' | 'up', event: unknown) => {
    if (button === 'up') this.sceneBroadcastThrottle.flush();
    if (!this.props.excalidrawAPI || !this.portal.isOpen() || !this.props.isOnline) return;
    const coords = pointerClientCoords(event);
    if (!coords) return;
    const appState = this.props.excalidrawAPI.getAppState();
    const sceneCoords = viewportCoordsToSceneCoords(coords, appState);
    const currentTool = appState.activeTool.type;
    const displayTool: 'laser' | 'pointer' = currentTool === 'laser' ? 'laser' : 'pointer';
    const pointerData: PointerData = { x: sceneCoords.x, y: sceneCoords.y, tool: displayTool, button: button };
    this.portal.broadcastMouseLocation(pointerData, button);
  };

  private handlePointerMove = (event: PointerEvent) => {
    if (!this.props.excalidrawAPI || !this.portal.isOpen() || !this.props.isOnline) return;
    const appState = this.props.excalidrawAPI.getAppState();
    const sceneCoords = viewportCoordsToSceneCoords({ clientX: event.clientX, clientY: event.clientY }, appState);
    const currentTool = appState.activeTool.type;
    const displayTool: 'laser' | 'pointer' = currentTool === 'laser' ? 'laser' : 'pointer';
    const pointerData: PointerData = { x: sceneCoords.x, y: sceneCoords.y, tool: displayTool };
    this.portal.broadcastMouseLocation(pointerData, appState.cursorButton || 'up');
  };

  /* Scene */

  private addSceneChangeListeners = () => {
    if (!this.props.excalidrawAPI) return;
    // The onChange callback from Excalidraw provides elements and appState,
    // but we'll fetch the latest scene directly to ensure we have deleted elements for versioning.
    this.unsubExcalidrawSceneChange = this.props.excalidrawAPI.onChange(
      (_elements, appState, _files) => {
        this.handleSceneChange(appState);
      }
    );
  };

  private removeSceneChangeListeners = () => {
    if (this.unsubExcalidrawSceneChange) {
      this.unsubExcalidrawSceneChange();
      this.unsubExcalidrawSceneChange = null;
    }
  };

  private handleSceneChange = (currentAppState: AppState) => {
    if (!this.props.excalidrawAPI || !this.portal.isOpen() || !this.props.isOnline) {
      return;
    }

    // Broadcast AppState update
    if (currentAppState) {
      this.debouncedBroadcastAppState(currentAppState);
    }

    // Broadcast Scene (elements) update
    const allCurrentElements = this.props.excalidrawAPI.getSceneElementsIncludingDeleted();
    const currentSceneVersion = getSceneVersion(allCurrentElements);

    if (allCurrentElements.length === 0 && this.isInitialLoad) {
      // No elements in the scene is the temporary scene
      return;
    }

    // Handle version initialization (either fresh pad or loading from backend)
    if (this.lastBroadcastedSceneVersion === -1 || this.state.lastProcessedSceneVersion === -1) {
      // Initialize versions
      this.lastBroadcastedSceneVersion = currentSceneVersion;
      this.setState({ lastProcessedSceneVersion: currentSceneVersion });

      // Only broadcast if this is NOT an initial load (i.e., it's a genuinely fresh pad with user changes)
      // and there are elements to broadcast
      if (!this.isInitialLoad && allCurrentElements.length > 0) {
        this.portal.broadcastSceneUpdate('SCENE_UPDATE', allCurrentElements, false);
      }

      // Mark initial load as complete if it was an initial load
      if (this.isInitialLoad) {
        this.isInitialLoad = false;
      }

      return;
    }

    // Avoid broadcasting if the scene version hasn't actually increased from what this client last broadcasted
    // and isn't newer than what this client last processed from a remote update (prevents echo).
    if (currentSceneVersion > this.lastBroadcastedSceneVersion && currentSceneVersion > this.state.lastProcessedSceneVersion) {
      const intervalMs = sceneBroadcastIntervalMs(allCurrentElements.length);
      this.sceneBroadcastThrottle.request(intervalMs, () => {
        if (!this.props.excalidrawAPI || !this.portal.isOpen() || !this.props.isOnline) return;
        const latestElements = this.props.excalidrawAPI.getSceneElementsIncludingDeleted();
        const latestVersion = getSceneVersion(latestElements);
        if (latestVersion <= this.lastBroadcastedSceneVersion) return;
        // Send only changed elements (syncAll: false); Portal diffs by
        // per-element version, so coalesced frames lose nothing.
        this.portal.broadcastSceneUpdate('SCENE_UPDATE', latestElements, false);
        this.lastBroadcastedSceneVersion = latestVersion;
      });
    }
    // Note: If currentSceneVersion <= this.lastBroadcastedSceneVersion but > this.state.lastProcessedSceneVersion,
    // it might indicate an undo/redo or a local change that didn't increment element versions.
    // The current logic avoids broadcasting in this specific case to prevent potential loops,
    // relying on the periodic full sync to eventually correct any minor inconsistencies.
  };

  /* Collaborators */

  private updateUsername = (user: UserInfo | null) => {
    const newUsername = user?.username || user?.id || "";
    if (this.state.username !== newUsername) {
      this.setState({ username: newUsername });
    }
  };

  private updateExcalidrawCollaborators = () => {
    if (!this.props.excalidrawAPI) return;
    const excalidrawCollaborators = new Map<SocketId, ExcalidrawCollaboratorType>();
    if (this.props.isOnline) {
      this.state.collaborators.forEach((collab, id) => {
        if (this.props.user && this.props.user.id === collab.id) return;

        excalidrawCollaborators.set(id, {
          id: collab.id,
          ...(collab.pointer ? { pointer: collab.pointer } : {}),
          ...(collab.username !== undefined ? { username: collab.username } : {}),
          ...(collab.button ? { button: collab.button } : {}),
          ...(collab.selectedElementIds ? { selectedElementIds: collab.selectedElementIds } : {}),
          ...(collab.color ? { color: collab.color } : {}),
          ...(collab.avatarUrl !== undefined ? { avatarUrl: collab.avatarUrl } : {}),
        });
      });
    }
    this.props.excalidrawAPI.updateScene({ collaborators: excalidrawCollaborators });
  };

  /* Portal & Core logic */

  handlePortalStatusChange = (status: ConnectionStatus, message?: string) => {
    this.setState({ connectionStatus: status });
    if (status === 'Open' && this.hasReceivedSceneInit && this.props.excalidrawAPI) {
      // Reconnected after a drop: push the full local scene so edits made
      // while offline reach the server even if it has no snapshot to send
      // back (empty pad). Server-side reconciliation is idempotent.
      const allCurrentElements = this.props.excalidrawAPI.getSceneElementsIncludingDeleted();
      if (allCurrentElements.length > 0) {
        this.portal.broadcastSceneUpdate('SCENE_UPDATE', allCurrentElements, true);
        this.lastBroadcastedSceneVersion = getSceneVersion(allCurrentElements);
      }
    }
    // Potentially update UI or take actions based on status
    if (status === 'Failed' || (status === 'Closed' && !this.portal.isOpen())) {
      // Clear collaborators if connection is definitively lost
      this.setState({ collaborators: new Map() }, () => {
        if (this.updateExcalidrawCollaborators) this.updateExcalidrawCollaborators();
      });
    }
  };

  public handlePortalMessage = (message: WebSocketMessage) => {
    const { type, connection_id, user_id } = message;
    const messageData = message.data as CollabMessageData | undefined;
    const senderIdString = connection_id || user_id;

    if (this.props.user?.id && senderIdString === this.props.user.id) return;
    if (!senderIdString) return;
    const senderId = senderIdString as SocketId;

    switch (type) {
      case 'user_joined': {
        const username = messageData?.username || senderIdString;
        console.debug(`[alcove] User joined: ${username}`);
        this.setState(prevState => {
          if (prevState.collaborators.has(senderId) || (this.props.user?.id && senderIdString === this.props.user.id)) return null;
          const newCollaborator: Collaborator = {
            id: user_id as SocketId,
            username: username,
            pointer: { x: 0, y: 0, tool: 'pointer' },
            color: getRandomCollaboratorColor(),
            userState: 'active',
          };
          const newCollaborators = new Map(prevState.collaborators);
          newCollaborators.set(user_id as SocketId, newCollaborator);
          return { collaborators: newCollaborators };
        });
        break;
      }
      case 'user_left': {
        console.debug(`[alcove] User left: ${user_id}`);
        this.setState(prevState => {
          if (!prevState.collaborators.has(user_id as SocketId) || (this.props.user?.id && user_id === this.props.user.id)) return null;
          const newCollaborators = new Map(prevState.collaborators);
          newCollaborators.delete(user_id as SocketId);
          return { collaborators: newCollaborators };
        });
        break;
      }
      case 'pointer_update': {
        if (!messageData?.pointer) return;
        const pointerDataIn = messageData.pointer as PointerData;
        if (messageData.button) pointerDataIn.button = messageData.button;
        this.setState(prevState => {
          const newCollaborators = new Map(prevState.collaborators);
          const existing = newCollaborators.get(user_id as SocketId);
          const updatedCollaborator: Collaborator = {
            ...(existing as Collaborator),
            pointer: pointerDataIn,
            button: pointerDataIn.button
          };
          newCollaborators.set(user_id as SocketId, updatedCollaborator);
          return { collaborators: newCollaborators };
        });
        break;
      }
      case 'scene_update': {
        const remoteElements = messageData?.elements as ExcalidrawElementType[] | undefined;
        const subtype = messageData?.update_subtype as string | undefined;

        if (remoteElements !== undefined && this.props.excalidrawAPI) {
          const restoredRemoteElements = restoreRemoteElements(remoteElements);

          if (subtype === 'SCENE_INIT' && !this.hasReceivedSceneInit) {
            // Full replacement — server is sending the authoritative saved state for this pad.
            // Do NOT reconcile with stale local elements from a previous pad.
            console.debug(`[alcove] SCENE_INIT received. Replacing canvas with ${remoteElements.length} elements.`);
            // `commitToHistory` was renamed to `captureUpdate` in newer
            // Excalidraw releases. Cast keeps the old shape working with the
            // current @atyrode fork; revisit when we pin the fork.
            this.props.excalidrawAPI.updateScene({ elements: restoredRemoteElements as ExcalidrawElementType[], commitToHistory: false } as Parameters<typeof this.props.excalidrawAPI.updateScene>[0]);
            const v = getSceneVersion(restoredRemoteElements);
            this.lastBroadcastedSceneVersion = v;
            this.setState({ lastProcessedSceneVersion: v });
            this.isInitialLoad = false;
            this.hasReceivedSceneInit = true;
          } else if (subtype === 'SCENE_INIT') {
            // Reconnect resync: the server re-sends its snapshot, but local
            // elements may carry edits made while disconnected. Reconcile
            // instead of replacing so offline work is kept and remote work
            // is adopted, then push the merged scene back so the server and
            // peers converge on the offline edits too.
            console.debug(`[alcove] SCENE_INIT received after reconnect. Reconciling ${remoteElements.length} elements with local scene.`);
            const localElements = this.props.excalidrawAPI.getSceneElementsIncludingDeleted();
            const currentAppState = this.props.excalidrawAPI.getAppState();
            const reconciled = reconcileElements(localElements, restoredRemoteElements as Parameters<typeof reconcileElements>[1], currentAppState);
            this.props.excalidrawAPI.updateScene({ elements: reconciled as ExcalidrawElementType[], commitToHistory: false } as Parameters<typeof this.props.excalidrawAPI.updateScene>[0]);
            const reconciledVersion = getSceneVersion(reconciled);
            this.setState({ lastProcessedSceneVersion: reconciledVersion });
            if (this.portal.isOpen()) {
              this.portal.broadcastSceneUpdate('SCENE_UPDATE', reconciled, true);
              this.lastBroadcastedSceneVersion = reconciledVersion;
            }
          } else {
            // Incremental update — reconcile with current local state
            console.debug(`[alcove] scene_update received. Elements count: ${remoteElements.length}`);
            const localElements = this.props.excalidrawAPI.getSceneElementsIncludingDeleted();
            const currentAppState = this.props.excalidrawAPI.getAppState();
            // restoreElements returns plain ordered elements; reconcileElements
            // wants them branded as remote — the brand is type-only.
            const reconciled = reconcileElements(localElements, restoredRemoteElements as Parameters<typeof reconcileElements>[1], currentAppState);
            this.props.excalidrawAPI.updateScene({ elements: reconciled as ExcalidrawElementType[], commitToHistory: false } as Parameters<typeof this.props.excalidrawAPI.updateScene>[0]);
            const reconciledVersion = getSceneVersion(reconciled);
            this.setState({ lastProcessedSceneVersion: reconciledVersion });
            if (this.lastBroadcastedSceneVersion === -1) {
              this.lastBroadcastedSceneVersion = reconciledVersion;
              this.isInitialLoad = false;
            }
          }
        }
        break;
      }
      case 'connected': {
        const collaboratorsList = messageData?.collaboratorsList;

        if (collaboratorsList && Array.isArray(collaboratorsList)) {
          console.debug(`[alcove] Received 'connected' message with ${collaboratorsList.length} collaborators.`);
          this.setState(prevState => {
            const newCollaborators = new Map<SocketId, Collaborator>();
            collaboratorsList.forEach(collabData => {

              console.debug(`[alcove] Collaborator data: ${JSON.stringify(collabData)}`);
              if (collabData.user_id && collabData.user_id !== this.props.user?.id) {

                const newCollaborator: Collaborator = {
                  id: collabData.user_id as SocketId,
                  username: collabData.username,
                  pointer: collabData.pointer || { x: 0, y: 0, tool: 'pointer' },
                  button: collabData.button || 'up',
                  selectedElementIds: collabData.selectedElementIds || {},
                  userState: collabData.userState || 'active',
                  color: collabData.color || getRandomCollaboratorColor(),
                  avatarUrl: collabData.avatarUrl || '',
                };
                newCollaborators.set(collabData.user_id as SocketId, newCollaborator);
              }
            });

            return { collaborators: newCollaborators };
          });
        } else {
          console.warn("[alcove] 'connected' message received without valid collaboratorsList.", messageData);
        }
        break;
      }
      default:
        console.warn(`Unknown message type received: ${type}`, messageData);
    }
  };

  render() {
    return null;
  }
}

export default Collab;
