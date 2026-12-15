import React from "react";
import { useTranslation } from "react-i18next";
import { Download, Maximize2, Play } from "lucide-react";
import { Excalidraw, MainMenu } from "@atyrode/excalidraw";
import type { ExcalidrawImperativeAPI, AppState } from "@atyrode/excalidraw/types";
import type { ExcalidrawEmbeddableElement, NonDeleted } from "@atyrode/excalidraw/element/types";
// Excalidraw's stylesheet ships with this lazy chunk (issue #34): the
// dashboard / document / settings first paint no longer downloads or
// parses it. It must load before the canvas mounts, which the dynamic
// import of this module guarantees.
import "@atyrode/excalidraw/index.css";
import { MainMenuConfig } from "./MainMenu";
import Collab from "../lib/collab/Collab";
import { lockEmbeddables, renderCustomEmbeddable } from "../CustomEmbeddableRenderer";
import { INITIAL_APP_DATA, HIDDEN_UI_ELEMENTS } from "../constants";
import type { UserInfo } from "../hooks/useAuthStatus";

export interface CanvasViewProps {
  excalidrawAPI: ExcalidrawImperativeAPI | null;
  excalidrawRefCallback: (api: ExcalidrawImperativeAPI | null) => void;
  langCode: string;
  user: UserInfo | undefined;
  isAuthenticated: boolean | undefined;
  isLoadingAuth: boolean;
  padId: string;
  onOpenDashboard: () => void;
  onNewDocument: () => void;
  onCommandPalette: () => void;
  onDailyNote: () => void;
  onGraph: () => void;
  onChat: () => void;
  onPresent: () => void;
  onExportPng: () => void;
}

/**
 * The Excalidraw canvas subtree, split out of App.tsx so the whole
 * @atyrode/excalidraw fork (~4 MB) loads lazily (issue #34). Everything
 * that statically imports the fork at runtime lives behind this module:
 * Excalidraw/MainMenu themselves, MainMenuConfig (AccountDialog, Tabs,
 * SettingsDialog), Collab (reconcile/restore helpers) and the embeddable
 * renderer. App.tsx only holds type-only imports plus the imperative
 * API handle, which stays null until this chunk has loaded and mounted;
 * every App effect that touches the API already guards on null, and
 * usePad applies the fetched scene as soon as the API appears.
 */
export default function CanvasView({
  excalidrawAPI,
  excalidrawRefCallback,
  langCode,
  user,
  isAuthenticated,
  isLoadingAuth,
  padId,
  onOpenDashboard,
  onNewDocument,
  onCommandPalette,
  onDailyNote,
  onGraph,
  onChat,
  onPresent,
  onExportPng,
}: CanvasViewProps) {
  const { t } = useTranslation();
  return (
    <Excalidraw
      excalidrawAPI={excalidrawRefCallback}
      initialData={INITIAL_APP_DATA}
      langCode={langCode}
      UIOptions={{ hiddenElements: HIDDEN_UI_ELEMENTS }}
      onScrollChange={() => lockEmbeddables(excalidrawAPI?.getAppState())}
      validateEmbeddable={true}
      renderEmbeddable={(element: NonDeleted<ExcalidrawEmbeddableElement>, appState: AppState) =>
        renderCustomEmbeddable(element, appState, excalidrawAPI ?? undefined)
      }
      renderTopRightUI={() => (
        <div className="canvas-quick-controls">
          <button
            onClick={() => excalidrawAPI?.scrollToContent(excalidrawAPI.getSceneElements(), { fitToViewport: true })}
            title={t('canvas.fitToContent')}
            aria-label={t('canvas.fitToContent')}
          >
            <Maximize2 size={15} />
          </button>
          <button
            onClick={onPresent}
            title={t('canvas.presentation')}
            aria-label={t('canvas.presentation')}
          >
            <Play size={15} />
          </button>
          <button
            onClick={onExportPng}
            title={t('canvas.exportPng')}
            aria-label={t('canvas.exportPng')}
          >
            <Download size={15} /><span>PNG</span>
          </button>
        </div>
      )}
    >
      <MainMenuConfig
        MainMenu={MainMenu}
        excalidrawAPI={excalidrawAPI}
        onOpenDashboard={onOpenDashboard}
        onNewDocument={onNewDocument}
        onCommandPalette={onCommandPalette}
        onDailyNote={onDailyNote}
        onGraph={onGraph}
        onChat={onChat}
      />

      {excalidrawAPI && user && (
        <Collab
          excalidrawAPI={excalidrawAPI}
          user={user}
          isOnline={!!isAuthenticated}
          isLoadingAuth={isLoadingAuth}
          padId={padId}
        />
      )}
    </Excalidraw>
  );
}
